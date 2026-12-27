"""Cold verification, evidence retention and publication eligibility."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import time
from code_factory import review_policy
from code_factory.check_paths import referenced_paths
from code_factory.path_safety import checked_path
from code_factory.skill_inventory import skill_files
from code_factory.egm import validate_handoff
from code_factory.verification_policy import validate_policy, validate_evidence
from code_factory.cold_workspace import clone_candidate, env_for_checks

from code_factory.runtime import SETUP_GATES, UNRECORDED_MERGE, FactoryError, changed_entries, command, config, config_hash, diff_paths, dirty, git, invoke, protected, require_clean_base, require_committed_config, within


def sha_file(path):
    try:
        path = checked_path(path)
    except ValueError as exc:
        raise FactoryError(str(exc)) from exc
    if not path.is_file():
        raise FactoryError('Missing or symlinked evidence: ' + str(path))
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()



def forwarded(path):
    """The moved code that a forwarder at PATH runs, for pinning with it (ADR 009).

    `agent_bridge.py`, `test_report.py` and the other names in a checkout root forward through
    `_moved.py` to `src/code_factory/`. Pinning only the forwarder would let the code that really
    runs change without revoking verification, so the forwarder brings its moved module, the
    package's `__init__.py` and `_moved.py` with it. Any other file brings nothing.
    """
    path = Path(path)
    for home in (path.parent, path.parent.parent):
        moved = home / 'src' / 'code_factory'
        if not (home / '_moved.py').is_file():
            continue
        try:
            target = moved / path.relative_to(home)
        except ValueError:
            continue
        if path.suffix == '.py' and target.is_file():
            return [home / '_moved.py', moved / '__init__.py', target]
    return []


def bridge_code(argv):
    """(checkout root, code folder) for each absolute agent_bridge.py in ARGV.

    The bridge's name in the checkout root forwards to src/code_factory/, where the bridge, its
    providers and its MCP servers now live. An older checkout kept them beside the bridge.
    """
    for arg in argv:
        if Path(arg).name == 'agent_bridge.py' and Path(arg).is_absolute():
            home = Path(arg).resolve().parent
            moved = home / 'src' / 'code_factory'
            yield (home, moved) if (moved / 'agent_bridge.py').is_file() else (home, home)


def toolchain_identity(c):
    """Pin direct external executables/scripts/skills, not transitive dependencies."""
    files = {}

    def pin(path):
        if path.is_file():
            path = path.resolve()
            files[str(path)] = sha_file(path)
            for module in forwarded(path):
                if module.is_file():
                    files[str(module.resolve())] = sha_file(module)

    specs = list(c['commands'].values()) + [{'argv': x} for x in c['checks']] + c.get('verification', {}).get('checks', [])
    specs += [x['negative_control'] for x in c.get('verification', {}).get('checks', [])
              if 'negative_control' in x]
    for spec in specs:
        for i, arg in enumerate(spec.get('argv', [])):
            if '{' in arg:
                continue
            path = Path(shutil.which(arg) or arg) if i == 0 else Path(arg)
            if path.is_absolute():
                pin(path)
        argv = spec.get('argv', [])
        for home, code in bridge_code(argv):
            # The bridge runs each CLI through its provider module (providers/); pin them with it.
            for module in sorted(code.glob('providers/*.py')):
                pin(module)
            if (code / 'credentials.py').is_file():   # decides which saved login, if any, the run gets
                pin(code / 'credentials.py')
            names = []
            if '--memory-snapshot' in argv:
                names += ['memory_mcp.py', 'project_memory.py', 'fence.py']   # the memory server it starts
            if '--skill-catalog' in argv:
                names += ['skill_mcp.py', 'fence.py']   # the skill server it starts
            for name in names:
                # In a moved checkout the root name is a forwarder, and pin() follows it to the moved code.
                pin(home / name)
        skill = spec.get('primary_skill')
        if skill and Path(skill).is_file():
            path = Path(skill).resolve();files[str(path)] = sha_file(path)
        for helper in list(spec.get('support_skills', {}).values()) + list(spec.get('role_skills', {}).values()):
            files.update(skill_files(helper))
    for skill in c.get('on_demand_skills', []):
        # On-demand skills are pinned like role skills, so a body re-read for a later prompt is checked.
        files.update(skill_files(str(Path(skill).resolve())))
    return files


def acceptance_items(ticket):
    values = list(ticket['acceptance'])
    for section in ('ui', 'api', 'data', 'cross_cutting'):
        values.extend(ticket['spec'][section].get('acceptance', []))
    return values


def cold_checks(checkout, logs, c, ticket, base, head, checks):
    logs.mkdir(parents=True, exist_ok=False)
    evidence = {'version': 2, 'head': head, 'base': base,
                'tree': git(checkout, 'rev-parse', 'HEAD^{tree}'),
                'policy': config_hash(c), 'ticket': config_hash(ticket),
                'files': diff_paths(checkout, base, head),
                'acceptance': acceptance_items(ticket), 'checks': [], 'artifacts': {}, 'trusted_tools': toolchain_identity(c)}
    diff = logs / 'candidate.diff'
    diff.write_bytes(subprocess.check_output(['git', '-C', str(checkout), 'diff', '--binary', '--no-renames', base, head], timeout=60))
    evidence['artifacts'][str(diff)] = sha_file(diff)
    env = env_for_checks(checkout, logs.name + '-' + str(time.time_ns()))
    # Preliminary commands are rerun too; ignored builder files cannot supply their inputs.
    for n, argv in enumerate(c['checks']):
        log = logs / f'preflight-{n}.log'
        invoke(command({'argv': argv}, {'worktree': checkout}), checkout, log, c['timeout_seconds'], env=env)
        evidence['artifacts'][str(log)] = sha_file(log)
    for check in checks:
        check_logs = logs / 'checks' / check['id']
        check_logs.mkdir(parents=True)
        report = check_logs / 'reports' / check['report']
        report.parent.mkdir(parents=True, exist_ok=True)
        if report.exists() or report.is_symlink():
            raise FactoryError('Cold report already exists')
        log = check_logs / 'positive.log'
        argv = command(check, {'worktree': checkout, 'report': report, 'test_mode': 'pass'})
        started = time.monotonic()
        invoke(argv, checkout, log, c['timeout_seconds'], env=env)
        counts = validate_evidence(report, check)
        negative = negative_control(checkout, check_logs, c, base, head, check, counts, evidence['artifacts'])
        evidence['checks'].append({'id': check['id'], 'kind': check['kind'], 'argv': argv,
                                   'counts': counts, 'report': str(report), 'negative_control': negative,
                                   'seconds': round(time.monotonic() - started, 6)})
        evidence['artifacts'][str(log)] = sha_file(log)
        evidence['artifacts'][str(report)] = sha_file(report)
        if dirty(checkout) or git(checkout, 'rev-parse', 'HEAD') != head:
            raise FactoryError('Cold check modified the candidate checkout')
    if dirty(checkout) or git(checkout, 'rev-parse', 'HEAD') != head:
        raise FactoryError('Cold verification changed candidate')
    evidence['digest'] = config_hash(evidence)
    (logs / 'manifest.json').write_text(json.dumps(evidence, indent=2), encoding='utf-8')
    return evidence


def negative_control(source, logs, c, base, head, check, passing, artifacts):
    """Apply a trusted defect in a separate clone; rerun the identical test command.

    Only declared assertion failures count. Crashes, collection errors, missing
    tests, a surviving mutation or a changed test inventory all block readiness.
    """
    checkout = logs / ('negative-' + check['id'])
    clone_candidate(source, checkout, head, base)
    env = env_for_checks(checkout, 'negative-' + check['id'])
    for n, argv in enumerate(c['checks']):
        log = logs / f"{check['id']}-negative-preflight-{n}.log"
        invoke(command({'argv': argv}, {'worktree': checkout}), checkout, log, c['timeout_seconds'], env=env)
        artifacts[str(log)] = sha_file(log)
    if dirty(checkout) or git(checkout, 'rev-parse', 'HEAD') != head:
        raise FactoryError('Negative-control preflight changed candidate')
    tracked = set(git(checkout, 'ls-tree', '-r', '--name-only', '-z', head).split('\0'))
    check_inputs = referenced_paths(c, checkout, tracked - {''}, source)
    mutation = check['negative_control']
    mutation_log = logs / (check['id'] + '-mutation.log')
    mutation_argv = command(mutation, {'worktree': checkout})
    invoke(mutation_argv, checkout, mutation_log, c['timeout_seconds'], env=env)
    paths = dirty(checkout)
    if not paths or git(checkout, 'rev-parse', 'HEAD') != head:
        raise FactoryError('Negative control must modify production files without changing HEAD')
    for path in paths:
        if any(p == '.' or within(path, p) for p in check_inputs):
            raise FactoryError('Negative control changed a configured check input: ' + path)
        is_test, is_config = verification_sensitive(path)
        if protected(path) or is_test or is_config or any(within(path, p) for p in c.get('protected_paths', [])):
            raise FactoryError('Negative control changed a test or protected input: ' + path)
    refuse_links(checkout, head)
    for path in paths:
        target = checkout / path
        try:
            checked_path(target, root=checkout)
        except ValueError as exc:
            raise FactoryError('Negative control introduced an unsafe path') from exc
    diff = logs / (check['id'] + '-mutation.diff')
    diff.write_bytes(subprocess.check_output(['git', '-C', str(checkout), 'diff', '--binary', head], timeout=60))
    # Retain untracked additions/deletions as well as the tracked patch.
    mutation_files = {path: sha_file(checkout / path) if (checkout / path).is_file() else None for path in paths}
    report = logs / 'negative-reports' / check['report']
    report.parent.mkdir(parents=True, exist_ok=True)
    if report.exists() or report.is_symlink():
        raise FactoryError('Negative-control report already exists')
    log = logs / (check['id'] + '-negative.log')
    argv = command(check, {'worktree': checkout, 'report': report, 'test_mode': 'fail'})
    invoke(argv, checkout, log, c['timeout_seconds'], env=env)
    failing = validate_evidence(report, check, expect_failure=True)
    base_run = {}
    def base_ids():
        base_run['report'] = base_inventory(source, logs, c, base, check, artifacts)
        return retained_base_ids(base_run['report'], check, artifacts)
    new_tests_caught = validate_negative_result(check, passing, failing, base_ids)
    if (git(checkout, 'rev-parse', 'HEAD') != head or set(dirty(checkout)) != set(paths) or
            mutation_files != {path: sha_file(checkout / path) if (checkout / path).is_file() else None for path in paths}):
        raise FactoryError('Negative test command changed the controlled mutation')
    for path in (mutation_log, diff, report, log):
        artifacts[str(path)] = sha_file(path)
    return {'head': head, 'base': base, 'argv': argv, 'mutation_argv': mutation_argv,
            'mutation_files': mutation_files, 'diff': str(diff), 'report': str(report), 'counts': failing,
            'new_tests_caught': new_tests_caught, 'base_report': base_run.get('report')}


def base_inventory(source, logs, c, base, check, artifacts):
    """Run the check on the untouched base in its own fresh clone; return the report path.

    The report is hashed into the evidence artifacts, so publication can re-read
    the base inventory instead of rerunning it. Run only when the mutation also fails tests beyond the declared ones, to
    tell the candidate's own new tests apart from tests that already existed.
    """
    checkout = logs / ('base-' + check['id'])
    clone_candidate(source, checkout, base, base)
    env = env_for_checks(checkout, 'base-' + check['id'])
    for n, argv in enumerate(c['checks']):
        log = logs / f"{check['id']}-base-preflight-{n}.log"
        invoke(command({'argv': argv}, {'worktree': checkout}), checkout, log, c['timeout_seconds'], env=env)
        artifacts[str(log)] = sha_file(log)
    report = logs / 'base-reports' / check['report']
    report.parent.mkdir(parents=True, exist_ok=True)
    if report.exists() or report.is_symlink():
        raise FactoryError('Base inventory report already exists')
    log = logs / (check['id'] + '-base.log')
    invoke(command(check, {'worktree': checkout, 'report': report, 'test_mode': 'pass'}),
           checkout, log, c['timeout_seconds'], env=env)
    if dirty(checkout) or git(checkout, 'rev-parse', 'HEAD') != base:
        raise FactoryError('Base inventory run changed the base checkout')
    for path in (log, report):
        artifacts[str(path)] = sha_file(path)
    return str(report)


def retained_base_ids(report, check, artifacts):
    """Base test IDs from a base-inventory report held, hashed, in the evidence artifacts."""
    if not report or report not in artifacts or sha_file(report) != artifacts[report]:
        raise FactoryError('Base test inventory is missing from the retained evidence')
    return {t['id'] for t in validate_evidence(report, check)['tests']}


def validate_negative_result(check, passing, failing, base_ids=None):
    """The mutation must fail every declared test, and nothing else that existed on base.

    Extra failures are allowed only in tests the candidate added: a new test
    that catches the injected defect is extra coverage, not a broken control.
    `base_ids` is a callable giving the base inventory; it is only consulted
    when there are extra failures.
    """
    positive_ids = {t['id'] for t in passing['tests']}
    negative_ids = {t['id'] for t in failing['tests']}
    failed_ids = {t['id'] for t in failing['tests'] if t['status'] == 'failed'}
    expected = set(check['negative_control']['expected_failures'])
    if not expected or positive_ids != negative_ids or not expected <= failed_ids:
        raise FactoryError('Negative control did not fail the declared tests in the passing inventory')
    extra = failed_ids - expected
    if extra:
        try:
            existing = base_ids() if base_ids else positive_ids
        except FactoryError as exc:
            raise FactoryError('Negative control failed undeclared tests and the base test inventory could not be '
                               'established, so they cannot be shown to be new: ' + str(exc)) from exc
        if extra & existing:
            raise FactoryError('Negative control failed tests that already existed on base beyond the declared ones: '
                               + ', '.join(sorted(extra & existing)))
    return sorted(extra)


def check_evidence_files(evidence):
    if not isinstance(evidence, dict) or not evidence.get('artifacts') or not evidence.get('checks'):
        raise FactoryError('Cold evidence missing')
    payload = dict(evidence)
    digest = payload.pop('digest', None)
    if digest != config_hash(payload):
        raise FactoryError('Cold evidence digest mismatch')
    for path, expected in {**evidence['artifacts'], **evidence.get('trusted_tools', {})}.items():
        if sha_file(path) != expected:
            raise FactoryError('Cold evidence artifact changed: ' + path)


def validate_review_evidence(review, evidence, ticket):
    if review.get('verdict') != 'PASS':
        return
    expected = list(range(len(acceptance_items(ticket))))
    covered = review.get('acceptance_covered')
    if (review.get('evidence_digest') != evidence.get('digest') or
            review.get('tests_confirmed') is not True or
            not isinstance(covered, list) or any(type(x) is not int for x in covered) or sorted(covered) != expected or
            not isinstance(review.get('covered_files'), list) or
            sorted(review['covered_files']) != evidence.get('files')):
        raise FactoryError('Review lacks complete file/acceptance/test evidence attestation')
    observed = {(check['id'], test['id']) for check in evidence.get('checks', [])
                for test in check['counts']['tests'] if test['status'] == 'passed'}
    mappings = review.get('acceptance_tests')
    if not isinstance(mappings, list) or len(mappings) != len(expected):
        raise FactoryError('Review must map every acceptance criterion to named tests')
    indices = set()
    for mapping in mappings:
        if (not isinstance(mapping, dict) or set(mapping) != {'acceptance', 'tests'} or
                type(mapping['acceptance']) is not int or mapping['acceptance'] not in expected or
                mapping['acceptance'] in indices or not isinstance(mapping['tests'], list) or not mapping['tests']):
            raise FactoryError('Invalid or duplicate acceptance-to-test mapping')
        indices.add(mapping['acceptance'])
        references = set()
        for reference in mapping['tests']:
            if (not isinstance(reference, dict) or set(reference) != {'check', 'test'} or
                    not all(isinstance(v, str) for v in reference.values())):
                raise FactoryError('Invalid test reference')
            key = (reference['check'], reference['test'])
            if key not in observed or key in references:
                raise FactoryError('Review cites an unknown, non-passing or duplicate test')
            references.add(key)


def refuse_links(repo, rev):
    for line in git(repo, 'ls-tree', '-r', rev).splitlines():
        if line.startswith(('120000 ', '160000 ')):
            raise FactoryError('Symlinks/submodules require an isolated runner; local mode refuses this repository: '
                               + line.split('\t', 1)[-1])


MANIFESTS = {'package.json', 'package-lock.json', 'npm-shrinkwrap.json', 'pnpm-lock.yaml', 'pnpm-workspace.yaml',
             'bun.lockb', '.npmrc', '.yarnrc', '.yarnrc.yml', 'pyproject.toml', 'pytest.ini', 'tox.ini', 'setup.cfg',
             'setup.py', 'conftest.py', 'noxfile.py', 'pipfile', 'go.mod', 'go.sum', 'cargo.toml', 'gemfile',
             'pom.xml', 'build.gradle', 'build.gradle.kts', 'settings.gradle', 'composer.json', '.gitignore',
             '.gitattributes', '.gitmodules', 'makefile', 'dockerfile', 'justfile', 'taskfile.yml'}


TEST_DIRS = {'tests', 'test', '__tests__', '__snapshots__', 'e2e', 'cypress'}


def verification_sensitive(path):
    """(is_test, is_config) by name heuristics. Not exhaustive: add project-specific
    runners, wrappers and fixtures to protected_paths."""
    name = PurePosixPath(path).name.lower()
    stem = name.split('.', 1)[0]
    parts = [x.lower() for x in PurePosixPath(path).parts]
    test = (any(x in TEST_DIRS for x in parts) or name.startswith('test_') or stem.endswith(('_test', '-test'))
            or any(x in name for x in ('.test.', '.spec.', '.e2e.', '.snap')))
    config_file = (name in MANIFESTS or '.config.' in name or name.endswith('.lock') or name.startswith(('requirements', 'tsconfig', 'jsconfig', 'docker-compose', '.eslintrc', '.babelrc', '.env')))
    return test, config_file


def guard_verification_inputs(repo, ticket, base, head, c, source_repo=None):
    """Existing tests and runners require a separate policy-maintenance workflow.

    This is regression resistance, not protection from a malicious OS peer.
    """
    tracked = set(git(repo, 'ls-tree', '-r', '--name-only', '-z', base).split('\0'))
    tracked.update(git(repo, 'ls-tree', '-r', '--name-only', '-z', head).split('\0'))
    tracked.discard('')
    check_paths = referenced_paths(c, repo, tracked, source_repo)
    for status, path in changed_entries(repo, base, head):
        if any(p == '.' or within(path, p) for p in check_paths):
            raise FactoryError('Configured check input requires separate policy review: ' + path)
        test, config_file = verification_sensitive(path)
        if config_file or (test and status != 'A') or any(within(path, p) for p in c.get('protected_paths', [])):
            raise FactoryError('Verification-sensitive change requires separate policy review: ' + path)
    refuse_links(repo, head)



def verify_candidate(repo, c, row, require_pass=True, require_approval=True):
    head, base, branch = row['head_sha'], row['base_sha'], row['branch']
    work = Path(row['worktree'])
    if row['config_hash'] != config_hash(c) or config_hash(config(repo)) != config_hash(c):
        raise FactoryError('Configuration changed since verification; fresh review/checks required')
    if git(repo, 'rev-parse', c['base_ref']) != base or git(repo, 'rev-parse', 'HEAD') != base or dirty(repo, True):
        raise FactoryError('Base changed or is dirty; fresh review/checks required')
    require_committed_config(repo, c, base)
    if git(repo, 'rev-parse', 'refs/heads/' + branch) != head or git(work, 'rev-parse', 'HEAD') != head or dirty(work):
        raise FactoryError('Candidate changed or is dirty')
    review, checks = json.loads(row['review_json']), json.loads(row['checks_json'])
    if (require_pass and review.get('verdict') != 'PASS') or review.get('reviewed_head') != head or review.get('base') != base:
        raise FactoryError('Review does not match candidate')
    ticket = json.loads(row['ticket'])
    guard_verification_inputs(work, ticket, base, head, c, source_repo=repo)
    files = diff_paths(work, base, head)
    policy = c.get('review_policy', {})
    if set(review.get('lenses', {})) != set(review_policy.lenses(policy, files)):
        raise FactoryError('Required review lenses differ from candidate evidence')
    for lens in review['lenses']:
        r = review.get('lenses', {}).get(lens, {})
        if ((require_pass and (r.get('verdict') != 'PASS' or r.get('findings') != [])) or
                r.get('reviewed_head') != head or r.get('base') != base):
            raise FactoryError('Every required exact-head review lens must pass')
    ticket = json.loads(row['ticket'])
    validate_handoff(work, ticket, required=c.get('workflow') == 'egm')
    validate_handoff(repo, ticket, required=c.get('workflow') == 'egm')
    selected_checks = validate_policy(c, ticket)
    from code_factory.dispatch import reviewer_spec_for   # dispatch imports this module
    for lens, r in review['lenses'].items():
        artifact = r.get('artifact')
        if artifact:
            if sha_file(artifact['file']) != artifact['sha256']:
                raise FactoryError('Review result artifact changed')
            raw = json.loads(Path(artifact['file']).read_text(encoding='utf-8'))
            if raw != {k: v for k, v in r.items() if k not in ('artifact', 'evidence', 'routing')}:
                raise FactoryError('Review differs from original result artifact')
        elif c.get('repair_policy') is not None:
            raise FactoryError('Repair requires retained raw review artifacts; run fresh verification')
        for receipt in (r.get('routing'),):
            if receipt and sha_file(receipt['file']) != receipt['sha256']:
                raise FactoryError('Routing evidence changed')
        if review_policy.scripted_command(reviewer_spec_for(c, ticket, lens)) and (
                not review_policy.scripted_routing(r)):
            raise FactoryError('A scripted review lost its routing evidence; run fresh verification')
        evidence = r.get('evidence', {})
        validate_review_evidence(r, evidence, ticket)
        if evidence.get('head') != head or evidence.get('base') != base or evidence.get('policy') != config_hash(c):
            raise FactoryError('Cold evidence identity changed')
        check_evidence_files(evidence)
        if evidence.get('version') != 2 or evidence.get('ticket') != config_hash(ticket):
            raise FactoryError('Legacy or mismatched evidence requires fresh verification')
        if [x['id'] for x in evidence['checks']] != [x['id'] for x in selected_checks]:
            raise FactoryError('Evidence check inventory differs from policy')
        for check, receipt in zip(selected_checks, evidence['checks']):
            negative = receipt.get('negative_control', {})
            if negative.get('head') != head or negative.get('base') != base:
                raise FactoryError('Missing or stale negative control')
            for result, expect_failure in ((receipt, False), (negative, True)):
                report = result.get('report')
                if report not in evidence['artifacts'] or validate_evidence(report, check, expect_failure) != result['counts']:
                    raise FactoryError('Retained named report differs from manifest')
            validate_negative_result(check, receipt['counts'], negative['counts'],
                                     lambda: retained_base_ids(negative.get('base_report'), check, evidence['artifacts']))
    expected = {'head': head, 'policy': config_hash(c), 'cold': {k: v['evidence']['digest'] for k, v in review['lenses'].items()}}
    if checks != expected:
        raise FactoryError('Missing or stale cold check evidence')
    if policy.get('risk') is not None:
        scripted_risk = review_policy.scripted_command(c['commands'].get('risk_assessor'))
        risk = review_policy.check_risk(review.get('risk'), policy, files, head, base, ticket['role'] == 'critical',
                                        scripted=scripted_risk)
        if scripted_risk and not review_policy.scripted_routing(risk):
            raise FactoryError('A scripted risk assessment lost its routing evidence; run fresh verification')
        receipt = risk.get('routing')
        if receipt and sha_file(receipt['file']) != receipt['sha256']:
            raise FactoryError('Risk routing evidence changed')
        if require_approval and not review_policy.approved(review, head, config_hash(c)):
            raise FactoryError('Independent risk assessment requires exact-candidate human approval')
    return review


def candidate_currency(repo, c, row):
    """(verification_current, verification_error) for a READY or AWAITING_HUMAN row, as status reports them.

    `row` may hold `ticket` and `review_json` parsed (status, control plane) or as stored. The error is the
    reason verify_candidate refused, or UNRECORDED_MERGE when the head is already in the base, so a merge
    reconcile has not recorded yet is never mistaken for a candidate to rebuild. A refusal that starts with
    runtime.SETUP_GATES (configuration not committed, base checkout dirty or away from base_ref) is about
    the base checkout, not the candidate, and is reported before any candidate check."""
    snapshot = dict(row)
    for key in ('ticket', 'review_json'):
        if snapshot.get(key) is not None and not isinstance(snapshot[key], str):
            snapshot[key] = json.dumps(snapshot[key])
    try:
        # The gate first, against the current base: a local or uncommitted config edit reports the gate's own
        # message (runtime.CONFIG_GATE), not "Configuration changed since verification", which reads as stale.
        require_committed_config(repo, c, c['base_ref'])
        # Then the checkout: a stray file or another branch in the base would otherwise read as
        # "Base changed or is dirty", which is stale, and every candidate would be offered a rebuild.
        require_clean_base(repo, c)
        verify_candidate(repo, c, snapshot, require_approval=row['state'] == 'READY')
        return True, None
    except (AssertionError, FactoryError, OSError, KeyError, ValueError, TypeError) as exc:
        error = str(exc) or type(exc).__name__
        if error.startswith(SETUP_GATES):
            return False, error
    if row.get('head_sha'):
        try:
            merged = subprocess.run(['git', '-C', str(repo), 'merge-base', '--is-ancestor', row['head_sha'],
                                     c['base_ref']], capture_output=True, timeout=60).returncode == 0
        except (OSError, KeyError, subprocess.SubprocessError):
            merged = False
        if merged:
            return False, UNRECORDED_MERGE + '; run factory.py reconcile --execute to record it'
    return False, error


def strict_routing(spec):
    return isinstance(spec, dict) and '--strict-routing' in spec.get('argv', [])


def routing_evidence(result_path, spec):
    """The bridge's routing evidence for one agent run; required when the command pins routing."""
    path = Path(result_path).with_name(Path(result_path).stem + '.routing.json')
    scripted = review_policy.scripted_command(spec)
    if path.is_symlink() or not path.is_file():
        if strict_routing(spec):
            raise FactoryError(f'Missing routing evidence {path.name} for a strict-routing command')
        if scripted:
            raise FactoryError(f'Missing routing evidence {path.name} for a scripted command')
        return None
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('outcome') != 'ok':
        raise FactoryError(f'Routing evidence {path.name} does not record a successful run')
    if scripted or data.get('provider') == 'scripted':
        # Never shown as an AI run: no model, no token usage, and the fixture that produced it.
        if (not scripted or data.get('provider') != 'scripted' or data.get('ai_generated') is not False
                or data.get('model') != 'not_applicable' or data.get('token_usage') != 'not_applicable'):
            raise FactoryError(f'Routing evidence {path.name} does not match the scripted command')
        return {'file': str(path), 'sha256': sha_file(path), 'provider': 'scripted', 'ai_generated': False,
                'model': 'not_applicable', 'token_usage': 'not_applicable', 'script': data.get('script'),
                'requested_model': None, 'requested_effort': None, 'served_models': None,
                'served_models_verified': False, 'total_cost_usd': None, 'duration_ms': None, 'num_turns': None}
    if strict_routing(spec):
        if data.get('schema') != 1 or type(data.get('exit_code')) is not int or data['exit_code'] != 0:
            raise FactoryError('Invalid routing evidence schema or exit status')
        for field, expected in (('provider', spec.get('provider')), ('requested_model', spec.get('model')),
                                ('requested_effort', spec.get('effort'))):
            if not expected or data.get(field) != expected:
                raise FactoryError('Routing evidence does not match configured ' + field)
    return {'file': str(path), 'sha256': sha_file(path), 'provider': data.get('provider'),
            'requested_model': data.get('requested_model'), 'requested_effort': data.get('requested_effort'),
            'served_models': data.get('served_models'),
            'served_models_verified': data.get('served_models_verified', False), 'total_cost_usd': data.get('total_cost_usd'),
            'duration_ms': data.get('duration_ms'), 'num_turns': data.get('num_turns')}
