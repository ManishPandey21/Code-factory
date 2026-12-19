"""Controller-side knowledge derived from recorded candidates.

Assets (what exists) and exploration (what was tried) are written only by the
controller, from diffs, check reports and ledger state. The one exception is
`interface` assets, copied from the builder's handoff and marked source='builder'.
"""
import ast
import hashlib
import json
from pathlib import Path
import re
import time

OUTCOMES = ('READY', 'AWAITING_HUMAN', 'BLOCKED', 'REJECTED')
FAILED = ('BLOCKED', 'REJECTED')
SUMMARY_CHARS = 300

ASSETS_SCHEMA = '''CREATE TABLE IF NOT EXISTS assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT, goal_id TEXT, ticket_id TEXT NOT NULL, head_sha TEXT NOT NULL,
    kind TEXT NOT NULL, name TEXT NOT NULL, path TEXT, source TEXT NOT NULL, status TEXT NOT NULL,
    evidence_sha256 TEXT, at REAL NOT NULL)'''
EXPLORATION_SCHEMA = '''CREATE TABLE IF NOT EXISTS exploration (
    id INTEGER PRIMARY KEY AUTOINCREMENT, goal_id TEXT, ticket_id TEXT NOT NULL, attempt INTEGER NOT NULL,
    head_sha TEXT, outcome TEXT NOT NULL, verdict TEXT, fingerprint TEXT NOT NULL, summary TEXT NOT NULL,
    evidence_sha256 TEXT, at REAL NOT NULL)'''


def fingerprint(text):
    """Stable identity of a failure across attempts: ids, hashes, paths and numbers removed."""
    text = (text or '').lower()
    text = re.sub(r'[0-9a-f]{7,64}', '<hex>', text)
    text = re.sub(r'(?:[a-z]:)?[/\\][^\s\'"]+', '<path>', text)
    text = re.sub(r'\d+(?:\.\d+)?', '<n>', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]


def _module(path):
    return path[:-3].replace('/', '.') if path.endswith('.py') else None


def _is_added_test(test_id, added_files):
    if '::' in test_id:
        return test_id.split('::', 1)[0] in added_files
    try:
        parts = json.loads(test_id)
    except ValueError:
        return False
    if not (isinstance(parts, list) and len(parts) >= 2 and all(isinstance(x, str) for x in parts)):
        return False
    for path in added_files:
        module = _module(path)
        if module and (parts[1] == module or parts[1].startswith(module + '.')):
            return True
    return False


def candidate_tests(review, added_files):
    """Test ids from passing evidence reports whose file part is among the added files."""
    from verification_policy import validate_evidence
    found = set()
    lenses = (review or {}).get('lenses')
    for lens in (lenses.values() if isinstance(lenses, dict) else []):
        checks = ((lens or {}).get('evidence') or {}).get('checks')
        for check in (checks if isinstance(checks, list) else []):
            if not isinstance(check, dict) or not check.get('report'):
                continue
            try:
                data = validate_evidence(Path(check['report']), {**check, 'min_tests': check.get('min_tests') or 1})
            except Exception:  # noqa: BLE001 - an unreadable report contributes nothing
                continue
            for test in data['tests']:
                if test['status'] == 'passed' and _is_added_test(test['id'], added_files):
                    found.add(test['id'])
    return sorted(found)


def _sha256(text):
    return hashlib.sha256(text.encode('utf-8', 'surrogateescape')).hexdigest()


def _ticket(row):
    try:
        t = json.loads(row['ticket'])
    except (TypeError, ValueError, KeyError):
        return {}
    return t if isinstance(t, dict) else {}


def _goal_id(row):
    goal = _ticket(row).get('goal')
    return goal if isinstance(goal, str) else None


def _review(row):
    try:
        review = json.loads(row.get('review_json') or 'null')
    except ValueError:
        return None
    return review if isinstance(review, dict) else None


def _event(con, ticket_id, details):
    from records import record
    state = con.execute('SELECT state FROM tickets WHERE id=?', (ticket_id,)).fetchone()
    if state is None:
        raise ValueError(f'unknown ticket: {ticket_id}')
    record(con, ticket_id, state[0], details)


def _report_tests(review, added):
    """(test id, sha256 of the report it came from) for new passing tests of added files."""
    found = {}
    lenses = (review or {}).get('lenses')
    for lens in (lenses.values() if isinstance(lenses, dict) else []):
        checks = ((lens or {}).get('evidence') or {}).get('checks')
        for check in (checks if isinstance(checks, list) else []):
            if not isinstance(check, dict) or not check.get('report'):
                continue
            single = {'lenses': {'one': {'evidence': {'checks': [check]}}}}
            tests = [t for t in candidate_tests(single, added) if t not in found]
            if not tests:
                continue
            try:
                digest = hashlib.sha256(Path(check['report']).read_bytes()).hexdigest()
            except OSError:
                continue
            for test in tests:
                found[test] = digest
    return sorted(found.items())


def _symbols(repo, head, path):
    from runtime import FactoryError, git
    try:
        tree = ast.parse(git(repo, 'show', f'{head}:{path}'))
    except (FactoryError, SyntaxError, ValueError):
        return []
    return [node.name for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]


def record_assets(con, repo: Path, row: dict) -> int:
    """Record what a READY/AWAITING_HUMAN candidate produced, from its diff, reports and handoff."""
    from runtime import changed_entries, git
    row = dict(row)
    tid, base, head = row['id'], row['base_sha'], row['head_sha']
    entries = changed_entries(repo, base, head)
    diff_sha = _sha256(git(repo, 'diff', '--no-renames', base, head))
    added = {path for status, path in entries if status == 'A'}
    found = [('file', path, path, 'controller', diff_sha) for _, path in entries]
    for test, report_sha in _report_tests(_review(row), added):
        found.append(('test', test, test.split('::', 1)[0] if '::' in test else None, 'controller', report_sha))
    for status, path in entries:
        if status != 'D' and path.endswith('.py'):
            found.extend(('symbol', name, path, 'controller', diff_sha) for name in _symbols(repo, head, path))
    try:
        handoff = json.loads(row.get('handoff_json') or 'null')
    except ValueError:
        handoff = None
    if isinstance(handoff, dict) and isinstance(handoff.get('interfaces'), list):
        found.extend(('interface', i, None, 'builder', None) for i in handoff['interfaces'] if isinstance(i, str))
    # Rows of an earlier candidate of the same ticket no longer describe what it offers.
    withdrawn = con.execute("UPDATE assets SET status='withdrawn' WHERE ticket_id=? AND head_sha!=? AND status='candidate'",
                            (tid, head)).rowcount
    if withdrawn:
        _event(con, tid, {'action': 'assets_status', 'status': 'withdrawn', 'count': withdrawn, 'reason': 'new candidate'})
    goal, now = _goal_id(row), time.time()
    con.executemany('INSERT INTO assets(goal_id,ticket_id,head_sha,kind,name,path,source,status,evidence_sha256,at) '
                    "VALUES(?,?,?,?,?,?,?,'candidate',?,?)",
                    [(goal, tid, head, kind, name, path, source, sha, now) for kind, name, path, source, sha in found])
    _event(con, tid, {'action': 'assets', 'count': len(found)})
    return len(found)


def _finding_text(finding):
    if isinstance(finding, str):
        return finding
    if isinstance(finding, dict):
        for key in ('summary', 'title'):
            if isinstance(finding.get(key), str):
                return finding[key]
    return json.dumps(finding, sort_keys=True)


def _review_findings(review):
    """Per-lens findings in the shape autopilot.review_findings fingerprints for its repair loop.

    CHANGES_REQUIRED lenses come first (exactly autopilot's input, so both fingerprints agree);
    without any, findings of any lens are used.
    """
    lenses = (review or {}).get('lenses')
    with_findings = [(name, lens) for name, lens in sorted(lenses.items() if isinstance(lenses, dict) else [])
                     if isinstance(lens, dict) and isinstance(lens.get('findings'), list) and lens['findings']]
    required = [(n, lens) for n, lens in with_findings if lens.get('verdict') == 'CHANGES_REQUIRED']
    return [{'lens': n, 'findings': lens['findings']} for n, lens in (required or with_findings)]


def _failure(row, review, outcome):
    """(fingerprint input, summary text): review findings first, else the ticket error, else the outcome."""
    findings = _review_findings(review)
    if findings:
        summaries = '\n'.join(_finding_text(f) for entry in findings for f in entry['findings'])
        return json.dumps(findings, sort_keys=True), summaries
    text = row.get('error') or outcome
    return text, text


def record_exploration(con, row: dict, outcome: str):
    """One row per attempt outcome, in the caller's transaction, with its ledger event.

    A repeat of the ticket's latest row (same attempt, head, outcome and fingerprint,
    e.g. READY rewritten when a draft PR is recorded) adds nothing; returns the row id or None.
    """
    if outcome not in OUTCOMES:
        raise ValueError(f'not an exploration outcome: {outcome}')
    row = dict(row)
    review = _review(row)
    key, text = _failure(row, review, outcome)
    values = {'goal_id': _goal_id(row), 'ticket_id': row['id'], 'attempt': row.get('attempts') or 0,
              'head_sha': row.get('head_sha'), 'outcome': outcome,
              'verdict': review.get('verdict') if review and isinstance(review.get('verdict'), str) else None,
              'fingerprint': fingerprint(key), 'summary': text[:SUMMARY_CHARS],
              'evidence_sha256': _sha256(row['review_json']) if review else None, 'at': time.time()}
    last = con.execute('SELECT attempt, head_sha, outcome, fingerprint FROM exploration WHERE ticket_id=? '
                       'ORDER BY id DESC LIMIT 1', (row['id'],)).fetchone()
    if last and tuple(last) == (values['attempt'], values['head_sha'], outcome, values['fingerprint']):
        return None
    cursor = con.execute('INSERT INTO exploration(' + ','.join(values) + ') VALUES(' + ','.join('?' * len(values)) + ')',
                         list(values.values()))
    from records import record
    record(con, row['id'], outcome, {'action': 'exploration', 'id': cursor.lastrowid, 'outcome': outcome})
    return cursor.lastrowid


STATUS_FROM = {'merged': ('candidate',), 'candidate': ('merged',), 'withdrawn': ('candidate',)}


def set_asset_status(con, ticket_id: str, status: str, head_sha: str | None = None) -> int:
    """Move a ticket's asset rows (only those of head_sha, when given) to status; one ledger event when any
    row changed."""
    sources = STATUS_FROM[status]
    sql = f"UPDATE assets SET status=? WHERE ticket_id=? AND status IN ({','.join('?' * len(sources))})"
    args = [status, ticket_id, *sources]
    if head_sha is not None:
        sql, args = sql + ' AND head_sha=?', args + [head_sha]
    changed = con.execute(sql, args).rowcount
    if changed:
        details = {'action': 'assets_status', 'status': status, 'count': changed}
        if head_sha is not None:
            details['head'] = head_sha
        _event(con, ticket_id, details)
    return changed


def assets_merged(con, repo: Path, row: dict) -> int:
    """A ticket recorded MERGED at row['head_sha'] (in the caller's transaction): that head's rows become merged.

    A head with no rows yet (its attempt ended BLOCKED, or extraction failed) is recorded first; a failure
    there is logged as assets_failed and never undoes the merge."""
    from records import record
    row = dict(row)
    tid, head = row['id'], row['head_sha']
    if not con.execute('SELECT 1 FROM assets WHERE ticket_id=? AND head_sha=?', (tid, head)).fetchone():
        con.execute('SAVEPOINT merged_assets')
        try:
            record_assets(con, repo, row)
        except Exception as exc:  # noqa: BLE001 - asset extraction is a record, not a gate
            con.execute('ROLLBACK TO merged_assets')
            record(con, tid, 'MERGED', {'action': 'assets_failed', 'error': f'{type(exc).__name__}: {exc}'[:300]})
        con.execute('RELEASE merged_assets')
    return set_asset_status(con, tid, 'merged', head_sha=head)


def failed_approaches(con, ticket: dict, limit=10) -> list:
    """BLOCKED/REJECTED rows, newest first: the ticket's goal, or else tickets whose paths overlap its paths."""
    from runtime import overlap
    keys = ('id', 'ticket_id', 'attempt', 'outcome', 'verdict', 'fingerprint', 'summary')
    goal = ticket.get('goal')
    out = []
    if isinstance(goal, str):
        query = con.execute('SELECT * FROM exploration WHERE goal_id=? AND outcome IN (?,?) ORDER BY id DESC LIMIT ?',
                            (goal, *FAILED, limit))
        return [{k: r[k] for k in keys} for r in query]
    paths = {r['id']: _ticket(r).get('paths') or [] for r in con.execute('SELECT id, ticket FROM tickets')}
    mine = ticket.get('paths') or []
    for r in con.execute('SELECT * FROM exploration WHERE outcome IN (?,?) ORDER BY id DESC', FAILED):
        if len(out) == limit:
            break
        if overlap(mine, paths.get(r['ticket_id'], [])):
            out.append({k: r[k] for k in keys})
    return out
