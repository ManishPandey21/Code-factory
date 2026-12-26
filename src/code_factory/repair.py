"""Bounded repairs using controller reviews or allowlisted GitHub CI."""
import argparse
import itertools
import json
from pathlib import Path
import re
import subprocess
import time


# Routine, mechanical categories. A finding is auto-repairable only if its whole
# text is one mechanical form of an enabled category (see mechanical_template) and
# no HUMAN_REQUIRED pattern matches. Containing a phrase is not enough: any further
# prose may say what the code does, and no word list can enumerate that.
AUTO_CATEGORIES = {
    'lint': (r'\bunused (?:variable|argument|parameter|local)\b', r'\bline too long\b'),
    'imports': (r'\bunused imports?\b', r'\bunsorted imports?\b', r'\bimport (?:order|ordering|sorting)\b'),
    'test_naming': (r'\brename (?:the )?test\b(?: [\w.]*test[\w.]*)?(?: to test_\w+)?',
                    r"\btest (?:function |file )?name (?:does not|doesn't) (?:follow|match) "
                    r'(?:the )?(?:(?:test_|naming) )?convention\b'),
    'formatting': (r'\bwould reformat\b', r'\btrailing whitespace\b', r'\b(?:(?:missing|no) )?newline at end of file\b',
                   r'\bindentation \(expected \d+ spaces?\)', r'\binconsistent indentation\b',
                   r'\bmixed tabs and spaces\b'),
}
# The parts allowed around a mechanical phrase. None of them can hold a clause.
_PATH = r'(?=[\w./-]*(?:/|\.[a-z]))[\w./-]+'
_END = r'(?::\s*|\s+)'
_PREFIX = (rf'(?:{_PATH}(?: line \d+|:\d+(?::\d+)?)?{_END})?'
           r'(?:(?:ruff|flake8|pylint|eslint|stylelint|isort|black|prettier|gofmt|rustfmt|clang-format|clippy|'
           rf'golangci-lint){_END})?'
           rf'(?:(?-i:[A-Z]+\d+){_END})?')
_QUOTED = r'''[`'"][\w./-]+[`'"]'''
_WHERE = rf'(?: in {_PATH}| on line \d+)'
_MEASUREMENT = (r'(?: (?=\([^()]{0,40}\))\((?:[\d\s<>=,./:+-]|'
                r'\b(?:spaces?|tabs?|chars?|columns?|expected|got|found)\b)*\))?')


def mechanical_template(phrase):
    # Only the "unused ..." phrases take a bare name; elsewhere one loose word
    # could be a verb ("trailing whitespace corrupts").
    names = [_PATH, _QUOTED] + ([r'[\w.]+'] if phrase.startswith(r'\bunused') else [])
    return rf'{_PREFIX}{phrase}(?::? (?:{"|".join(names)}))?{_WHERE}?{_MEASUREMENT}'


def mechanical_message(finding):
    # The prose to hold to a template: a string finding, or a dict's message. Any
    # other string in the dict must be a path or a single token, never prose.
    if isinstance(finding, str):
        message = finding
    elif isinstance(finding, dict) and isinstance(finding.get('message'), str):
        for key, value in finding.items():
            if key == 'message' or type(value) is int or value is None:
                continue
            if (key not in ('file', 'path', 'line', 'column', 'rule', 'code', 'tool', 'severity') or
                    not isinstance(value, str) or not re.fullmatch(r'[\w./:-]*', value)):
                return ''
        message = finding['message']
    else:
        return ''
    return message.strip().removesuffix('.').rstrip()


# Any of these sends the whole review to a human, whatever else matches.
HUMAN_REQUIRED = (
    r'\bsecur', r'\bvulnerab', r'\binject', r'\bxss\b', r'\bcsrf\b', r'\bssrf\b', r'\bauth', r'\bsecret',
    r'\bcredential', r'\bpassword', r'\btoken', r'\bpermission', r'\bprivilege', r'\bsanitiz', r'\bescap',
    r'\bspec\b', r'\bspecification', r'\bacceptance', r'\brequirement', r'\barchitect', r'\bdesign',
    r'\bdrift', r'\bmigration', r'\bschema', r'\bdata loss', r'\brace condition', r'\bdeadlock',
    r'\bbehaviou?r', r'\bincorrect', r'\bwrong\b', r'\bbug\b', r'\bregression', r'\bcrash', r'\bbreak',
    r'\bcompatib', r'\bmissing tests?\b', r'\bcoverage', r'\buntested',
    # Negation and effect words: the finding describes what the code does.
    r'\binstead\b', r'\bnever\b', r'\bchange[sd]\b', r'\bdisabled\b', r'\bignore[sd]?\b', r'\beval\b',
    r'\breturns\b', r'\bnested\b', r'\bfail(?:s|ed)?\b', r'\boutputs?\b', r'\bresults?\b', r'\buser input\b',
    # "does not follow/match the convention" is the mechanical test-naming phrase.
    r"\b(?:does not|doesn't)\b(?! (?:follow|match) (?:the )?(?:(?:test_|naming) )?convention\b)",
)


def identifier_words(text):
    r'''The text with identifiers and paths split into words, for the HUMAN_REQUIRED search only.

    `\b` treats `_` as a word character and a camelCase name is one token, so
    `user_password`, `isAuthenticated` or `api/user_permissions.py` would hide a
    judgement word. A run of `_`, `-`, `/` or `.` before a letter or digit becomes a
    space (a trailing `test_` stays as written), and camelCase boundaries are split.
    '''
    text = re.sub(r'[_./-]+(?=[^\W_])', ' ', text)
    text = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1 \2', text)
    return re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', text)


def needs_judgement(text):
    return any(re.search(p, t, re.IGNORECASE) for t in (text, identifier_words(text)) for p in HUMAN_REQUIRED)


AUTO_LENSES = frozenset({'standards', 'spec'})
MAX_AUTO_FINDINGS = 20
MAX_FINDING_TEXT = 1000
MAX_FINDING_PARTS = 50


def validate_auto(auto):
    categories = auto.get('categories') if isinstance(auto, dict) and set(auto) == {'categories'} else None
    if (not isinstance(categories, list) or not categories or
            any(not isinstance(c, str) or c not in AUTO_CATEGORIES for c in categories) or
            len(set(categories)) != len(categories)):
        raise ValueError('repair_policy.auto requires a nonempty, duplicate-free categories list from: ' +
                         ', '.join(sorted(AUTO_CATEGORIES)))


def finding_parts(finding):
    # Iterative, so reviewer-controlled nesting depth cannot exhaust the stack.
    stack = [finding]
    while stack:
        value = stack.pop()
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            stack.extend(reversed(list(value.values())))
        elif isinstance(value, list):
            stack.extend(reversed(value))


def finding_text(finding):
    # The string values of one finding, bounded; structure is never trusted.
    return ' '.join(itertools.islice(finding_parts(finding), MAX_FINDING_PARTS))


def classify(auto, review, ticket):
    '''Decide deterministically whether a CHANGES_REQUIRED review may be repaired without a human.

    Returns {'auto': bool, 'reason': str, 'categories': [...]}. Conservative by
    construction: any doubt is a human decision.
    '''
    def human(reason):
        return {'auto': False, 'reason': reason, 'categories': []}
    if not auto:
        return human('automatic repair is not configured')
    if ticket.get('role') == 'critical':
        return human('critical tickets always need a human')
    if not isinstance(review, dict):
        return human('the review record is malformed')
    if review.get('verdict') != 'CHANGES_REQUIRED':
        return human('review verdict is ' + str(review.get('verdict')))
    risk = review.get('risk')
    if risk is not None and not isinstance(risk, dict):
        return human('the review risk is malformed')
    if risk is not None:
        # The assessor's own request, not the project's human_review_levels: a
        # repaired candidate at such a level still waits at the human risk gate.
        # The record's top-level requires_human includes those levels.
        assessment = risk.get('assessment')
        asks = (assessment if isinstance(assessment, dict) else risk).get('requires_human')
        if asks or risk.get('level') in ('high', 'critical'):
            return human('risk is high or the risk assessor asked for a human')
    findings = []
    lenses = review.get('lenses', {})
    if not isinstance(lenses, dict):
        return human('the review lenses are malformed')
    for name, result in lenses.items():
        if not isinstance(result, dict):
            return human('lens ' + str(name) + ' result is malformed')
        if result.get('verdict') == 'INCONCLUSIVE':
            return human('lens ' + name + ' is inconclusive')
        if result.get('verdict') == 'CHANGES_REQUIRED':
            if name not in AUTO_LENSES:
                return human('specialist lens ' + name + ' raised findings')
            if not isinstance(result.get('findings') or [], list):
                return human('lens ' + str(name) + ' findings are malformed')
            findings.extend(result.get('findings') or [])
    if not findings:
        return human('no recorded findings')
    if len(findings) > MAX_AUTO_FINDINGS:
        return human('too many findings for a narrow repair')
    matched = set()
    for finding in findings:
        # Text that would be cut off cannot be checked for judgement words.
        if len(list(itertools.islice(finding_parts(finding), MAX_FINDING_PARTS + 1))) > MAX_FINDING_PARTS:
            return human('finding has too many parts to classify')
        text = finding_text(finding)
        if not text.strip() or len(text) > MAX_FINDING_TEXT:
            return human('finding text is empty or too long to classify')
        if needs_judgement(text):
            return human('a finding needs human judgement')
        message = mechanical_message(finding)
        hits = [name for name in auto['categories']
                if any(re.fullmatch(mechanical_template(p), message, re.IGNORECASE) for p in AUTO_CATEGORIES[name])]
        if not hits:
            return human('a finding is not a recognised mechanical form of an enabled category')
        matched.update(hits)
    return {'auto': True, 'reason': 'every finding is routine', 'categories': sorted(matched)}


def validate_policy(policy):
    if policy is None:
        return
    if (not isinstance(policy, dict) or set(policy) - {'max_repairs', 'github', 'auto'} or
            type(policy.get('max_repairs')) is not int or not 1 <= policy['max_repairs'] <= 2):
        raise ValueError('repair_policy requires max_repairs between 1 and 2')
    if 'auto' in policy:
        validate_auto(policy['auto'])
    github = policy.get('github')
    if github is not None:
        if (not isinstance(github, dict) or set(github) != {'repository', 'workflow_ids'} or
                not isinstance(github['repository'], str) or
                not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', github['repository']) or
                not isinstance(github['workflow_ids'], list) or not github['workflow_ids'] or
                any(type(x) is not int or x <= 0 for x in github['workflow_ids'])):
            raise ValueError('GitHub repair requires repository and positive workflow_ids allowlist')


def api(path):
    # gh inherits the operator's existing authentication; no tokens are persisted.
    result = subprocess.run(['gh', 'api', path], capture_output=True, timeout=60)
    if result.returncode:
        raise ValueError('GitHub API request failed; no repair started')
    if len(result.stdout) > 4 * 1024 * 1024:
        raise ValueError('GitHub response exceeds repair evidence limit')
    try:
        data = json.loads(result.stdout.decode('utf-8'))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError('GitHub API returned invalid UTF-8 JSON; no repair started') from exc
    return require_object(data, 'API response')


def require_object(value, label):
    if not isinstance(value, dict):
        raise ValueError('Malformed GitHub ' + label + ': expected an object')
    return value


def require_text(obj, key, label):
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Malformed GitHub ' + label + ': expected nonempty ' + key)
    return value


def require_integer(obj, key, label):
    value = obj.get(key)
    if type(value) is not int or value <= 0:
        raise ValueError('Malformed GitHub ' + label + ': expected positive integer ' + key)
    return value


def validate_run(value):
    run = require_object(value, 'run')
    for key in ('id', 'workflow_id', 'run_attempt'):
        require_integer(run, key, 'run')
    for key in ('head_sha', 'event', 'status', 'conclusion', 'updated_at'):
        require_text(run, key, 'run')
    for key in ('repository', 'head_repository'):
        require_text(require_object(run.get(key), key), 'full_name', key)
    return run


def validate_jobs(value):
    response = require_object(value, 'jobs response')
    batch = response.get('jobs')
    if not isinstance(batch, list) or len(batch) > 100:
        raise ValueError('Malformed GitHub jobs response: expected at most 100 jobs')
    for item in batch:
        job = require_object(item, 'job')
        for key in ('run_id', 'run_attempt'):
            require_integer(job, key, 'job')
        for key in ('head_sha', 'status', 'conclusion', 'name'):
            require_text(job, key, 'job')
        steps = job.get('steps')
        if not isinstance(steps, list):
            raise ValueError('Malformed GitHub job: expected steps array')
        for item in steps:
            step = require_object(item, 'step')
            for key in ('name', 'conclusion'):
                require_text(step, key, 'step')
    return batch


def github_findings(policy, run_id, head, fetch=api):
    if type(run_id) is not int or run_id <= 0:
        raise ValueError('GitHub repair needs a positive --run-id')
    repo = policy['repository']
    path = f'repos/{repo}/actions/runs/{run_id}'
    run = validate_run(fetch(path))
    def identity(r):
        return {k: r.get(k) for k in ('id', 'head_sha', 'workflow_id', 'repository', 'head_repository',
                                    'event', 'status', 'conclusion', 'run_attempt', 'updated_at')}
    if (run.get('id') != run_id or run.get('head_sha') != head or
            run.get('workflow_id') not in policy['workflow_ids'] or
            run.get('repository', {}).get('full_name', '').lower() != repo.lower() or
            run.get('head_repository', {}).get('full_name', '').lower() != repo.lower() or
            run.get('event') not in ('push', 'pull_request') or run.get('status') != 'completed' or
            run.get('conclusion') not in ('failure', 'timed_out') or
            type(run.get('run_attempt')) is not int or run['run_attempt'] < 1):
        raise ValueError('CI source is not an allowed failed workflow for the exact candidate')
    jobs, pages = [], []
    for page in range(1, 11):
        response = fetch(path + f"/attempts/{run['run_attempt']}/jobs?per_page=100&page={page}")
        batch = validate_jobs(response)
        pages.append(response)
        for job in batch:
            if (job.get('head_sha') != head or job.get('run_id') != run_id or
                    job.get('run_attempt') != run['run_attempt'] or job.get('status') != 'completed'):
                raise ValueError('CI job identity or completion mismatch')
            if job.get('conclusion') in ('failure', 'timed_out'):
                jobs.append({'job': job.get('name'), 'conclusion': job['conclusion'],
                             'steps': [s.get('name') for s in job.get('steps', [])
                                       if s.get('conclusion') in ('failure', 'timed_out')]})
        if len(batch) < 100:
            break
    else:
        raise ValueError('CI run exceeds bounded job pagination')
    if not jobs or identity(validate_run(fetch(path))) != identity(run):
        raise ValueError('CI run changed while fetching, or has no failed jobs')
    return {'source': 'github', 'head': head, 'repository': repo, 'run_id': run_id,
            'run_attempt': run['run_attempt'], 'workflow_id': run['workflow_id'], 'findings': jobs}, {'run': run, 'pages': pages}


def repair_candidate(f, repo, home, c, args, auto=False):
    """Caller holds coordinator lock. One fresh attempt per invocation.

    With auto=True the source must be a recorded review that classify() accepts.
    """
    policy = c.get('repair_policy')
    validate_policy(policy)
    if policy is None:
        raise ValueError('Configure repair_policy before requesting repair')
    with f.connect(home) as con:
        f.require_unheld(con, args.ticket)
        row = con.execute('SELECT * FROM tickets WHERE id=?', (args.ticket,)).fetchone()
        table = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='repair_requests'").fetchone()
        if table and con.execute('SELECT 1 FROM repair_requests WHERE ticket_id=? AND head=?',
                                 (args.ticket, args.head)).fetchone():
            raise ValueError('This candidate already has a consumed repair request; inspect retained attempt history')
        rows = [dict(r) for r in con.execute('SELECT * FROM tickets')]
        for other in rows:
            other.update(f.control(con, other['id']))
    if not row or row['state'] not in ('BLOCKED', 'READY', 'AWAITING_HUMAN') or row['head_sha'] != args.head:
        raise ValueError('Repair requires the exact inactive candidate head')
    if row['attempts'] >= f.attempt_limit(c):
        raise ValueError('Repair/attempt budget exhausted; history cannot be reset')
    ticket = json.loads(row['ticket'])
    for other in rows:
        if other['id'] == args.ticket:
            continue
        if other['state'] in ('RUNNING', 'REVIEWING'):
            raise ValueError('Recover stale in-flight work before repair')
        if (f.reserved(other) and
                f.overlap(ticket['paths'], json.loads(other['ticket'])['paths'])):
            raise ValueError('Repair paths overlap another reserved ticket')
    review = f.verify_candidate(repo, c, row, require_pass=False, require_approval=False)
    raw = None
    if args.source == 'review':
        if args.run_id is not None:
            raise ValueError('--run-id applies only to GitHub sources')
        if review.get('verdict') != 'CHANGES_REQUIRED':
            raise ValueError('Repair requires a recorded CHANGES_REQUIRED review')
        findings = [{'lens': name, 'findings': r['findings']} for name, r in review['lenses'].items()
                    if r['verdict'] == 'CHANGES_REQUIRED' and r['findings']]
        if not findings:
            raise ValueError('No actionable recorded review findings')
        evidence = {'source': 'review', 'head': args.head, 'findings': findings,
                    'review_digest': f.config_hash(review)}
        if auto:
            decision = classify(policy.get('auto'), review, ticket)
            if not decision['auto']:
                raise ValueError('Not automatically repairable: ' + decision['reason'])
            evidence.update(mode='auto', categories=decision['categories'])
    elif auto:
        raise ValueError('Automatic repair accepts only recorded review findings')
    else:
        if not policy.get('github'):
            raise ValueError('GitHub repair requires an explicit workflow allowlist')
        evidence, raw = github_findings(policy['github'], args.run_id, args.head)
    f.validate_policy(c, ticket)
    f.validate_handoff(repo, ticket, required=c.get('workflow') == 'egm')
    builder = f.repair_builder_key(c, ticket, {'mode': 'auto'} if auto else None)
    for spec in [c['commands'][builder], f.reviewer_spec_for(c, ticket, 'standards'),
                 f.reviewer_spec_for(c, ticket, 'spec')] + [c['commands'][r] for r in
                 f.review_policy.required_commands(c.get('review_policy', {}))]:
        f.command(spec, {})
    # The automatic path can pick builder_routine, which run's preflight never checked for this
    # ticket; refuse here, before the claim spends an attempt.
    skill = Path(c['commands'][builder].get('primary_skill', ''))
    if not skill.is_absolute() or not skill.is_file():
        raise ValueError('Configure an existing absolute primary_skill path for ' + builder)
    print(json.dumps({'dry_run': not args.execute, 'ticket': args.ticket, 'candidate': args.head,
                      'source': args.source, 'automatic': auto, 'attempts_used': row['attempts'],
                      'findings': evidence['findings']}), flush=True)
    if not args.execute:
        return 0
    # Recheck immediately before consuming a repair; fetching remote CI can take time.
    f.verify_candidate(repo, c, row, require_pass=False, require_approval=False)
    if f.config_hash(f.config(repo)) != f.config_hash(c):
        raise ValueError('Configuration changed during repair preflight')
    receipt = home / 'logs' / ('repair-' + str(time.time_ns()) + '.json')
    receipt.parent.mkdir(exist_ok=True)
    receipt.write_text(json.dumps({'evidence': evidence, 'github': raw}, indent=2), encoding='utf-8')
    request = {'head': args.head, 'source': args.source, 'receipt': str(receipt), 'sha256': f.sha_file(receipt)}
    if auto:
        request.update(mode='auto', categories=evidence['categories'])
    # Claim, event and attempt transition commit atomically inside execute_ticket.
    # A crash before that transition leaves no consumed candidate; after it the
    # existing RUNNING recovery path applies and the attempt remains counted.
    f.execute_ticket(repo, home, c, ticket, row['base_sha'], repair=evidence, repair_request=request)
    with f.connect(home) as con:
        state = con.execute('SELECT state FROM tickets WHERE id=?', (args.ticket,)).fetchone()[0]
    print(json.dumps({'ticket': args.ticket, 'state': state}))
    return 0 if state in ('READY', 'AWAITING_HUMAN') else 1


def auto_repairs(f, repo, home, c, ticket_ids):
    """After a run, repair its BLOCKED tickets whose findings are all routine.

    Caller holds the coordinator lock and no ticket is in flight. Each ticket loops
    until it stops being BLOCKED or a repair is refused; every refusal is recorded.
    """
    if not (c.get('repair_policy') or {}).get('auto'):
        return
    from code_factory.autopilot import fingerprint  # imported here: autopilot imports this module
    for tid in ticket_ids:
        previous = None
        while True:
            with f.connect(home) as con:
                row = con.execute('SELECT * FROM tickets WHERE id=?', (tid,)).fetchone()
            if row is None or row['state'] != 'BLOCKED' or not row['head_sha'] or not row['review_json']:
                break
            try:
                if row['attempts'] >= f.attempt_limit(c):
                    raise ValueError('Repair/attempt budget exhausted')
                lenses = json.loads(row['review_json']).get('lenses', {})
                current = fingerprint(json.dumps(sorted(
                    json.dumps(r.get('findings'), sort_keys=True)
                    for r in lenses.values() if r.get('verdict') == 'CHANGES_REQUIRED')))
                if current == previous:
                    raise ValueError('The same findings remained after an automatic repair')
                previous = current
                args = argparse.Namespace(ticket=tid, head=row['head_sha'], source='review', run_id=None,
                                          execute=True)
                repair_candidate(f, repo, home, c, args, auto=True)
            except (ValueError, KeyError, TypeError, AttributeError, AssertionError, f.FactoryError) as exc:
                with f.connect(home) as con:
                    f.record(con, tid, 'BLOCKED', {'action': 'auto_repair_skipped', 'head': row['head_sha'],
                                                   'reason': str(exc)})
                print(json.dumps({'ticket': tid, 'auto_repair': 'skipped', 'reason': str(exc)}), flush=True)
                break
