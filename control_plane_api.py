"""Read-only data for the Control Plane: agent roster, human-gate queue, ticket detail.

Everything here is derived from recorded state (ledger, committed config, retained
logs, Git objects and the autopilot journal). Nothing is estimated or invented:
data the factory does not record is reported as not instrumented. No function in
this module changes a ticket, a file or a ref.
"""
from __future__ import annotations
from contextlib import contextmanager
import json
from pathlib import Path
import re
import sqlite3
import subprocess

from ticket_controls import control

SHA = re.compile(r'[0-9a-f]{40}')
TAIL = 6000
DIFF_LIMIT = 300_000
NOT_INSTRUMENTED = ['llm_tokens_and_cost', 'sandbox_cpu_ram', 'per_tool_call_trace']


@contextmanager
def _ledger(home):
    con = sqlite3.connect((Path(home) / 'ledger.sqlite3').resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        yield con
    finally:
        con.close()


def _config(repo):
    if repo is None:
        return None
    try:
        from runtime import config
        return config(Path(repo))
    except Exception:  # noqa: BLE001 - a broken config must not hide recorded history
        return None


def _rows(con):
    rows = []
    for r in con.execute('SELECT * FROM tickets ORDER BY updated DESC,id'):
        row = dict(r)
        row.update(control(con, row['id']))
        row['ticket'] = json.loads(row['ticket'])
        row['review_json'] = json.loads(row['review_json']) if row['review_json'] else None
        rows.append(row)
    return rows


def _kind(key):
    if key == 'risk_assessor':
        return 'risk_assessor'
    if key.startswith('reviewer'):
        return 'reviewer'
    return 'builder'


def _route(spec):
    argv = spec.get('argv') or ['?']
    return {'provider': spec.get('provider') or Path(str(argv[0])).name,
            'model': spec.get('model') or None, 'effort': spec.get('effort')}


def _reviewer_key(commands, ticket, lens):
    if ticket.get('role') == 'critical' and 'reviewer_' + lens + '_critical' in commands:
        return 'reviewer_' + lens + '_critical'
    return 'reviewer_' + lens if 'reviewer_' + lens in commands else 'reviewer'


def _journal(home, ticket=None, limit=40):
    path = Path(home) / 'autopilot' / 'journal.jsonl'
    if not path.is_file():
        return []
    events = []
    for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if ticket is None or ticket in str(event.get('ticket', '')).split(','):
            events.append(event)
    return events[-limit:]


def roster(home, repo=None):
    """Which agent role/route each ticket is assigned to, and what is active now."""
    c = _config(repo)
    with _ledger(home) as con:
        rows = _rows(con)
    commands = (c or {}).get('commands', {})
    agents = {key: {'key': key, 'kind': _kind(key), **_route(spec), 'active': [], 'assigned': []}
              for key, spec in commands.items()}
    from dispatch import builder_key
    for row in rows:
        t, state, review = row['ticket'], row['state'], row['review_json'] or {}
        if c is not None:
            try:
                builder = builder_key(c, t)
            except Exception:  # noqa: BLE001
                builder = None
            if builder in agents:
                agents[builder]['assigned'].append(row['id'])
                if state == 'RUNNING':
                    agents[builder]['active'].append(row['id'])
        for lens in (review.get('lenses') or {}):
            key = _reviewer_key(commands, t, lens)
            if key in agents:
                agents[key]['assigned'].append(row['id'])
        if state == 'REVIEWING':
            for key, agent in agents.items():
                if agent['kind'] in ('reviewer', 'risk_assessor'):
                    agent['active'].append(row['id'])
        if review.get('risk') and 'risk_assessor' in agents:
            agents['risk_assessor']['assigned'].append(row['id'])
    for agent in agents.values():
        agent['assigned'] = sorted(set(agent['assigned']))
        agent['status'] = 'active' if agent['active'] else 'idle'
    controller = [
        {'key': 'controller', 'kind': 'deterministic', 'status': 'active' if (Path(home) / 'coordinator.lock').exists() else 'idle',
         'detail': 'Allocates worktrees, runs checks and negative controls, records the ledger. Not an LLM.'},
        {'key': 'autopilot', 'kind': 'deterministic', 'status': 'active' if (Path(home) / 'autopilot.lock').exists() else 'idle',
         'detail': 'Re-dispatches guarded commands until only human decisions remain.',
         'last_event': (_journal(home, limit=1) or [None])[-1]},
    ]
    return {'agents': sorted(agents.values(), key=lambda a: (a['kind'], a['key'])), 'controller': controller,
            'subagent_budget': 0, 'configuration_loaded': c is not None, 'not_instrumented': NOT_INSTRUMENTED}


def _memory(home):
    path = Path(home) / 'autopilot' / 'memory.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


CATEGORY = {'diagnose': 'Escalated failure', 'human risk review': 'Risk approval',
            'release hold': 'Held by operator', 'review and merge draft PR': 'Merge',
            'publish or merge': 'Publish or merge', 'review repaired candidate, then publish': 'Repaired code review'}
PRIORITY = {'Escalated failure': 'critical', 'Risk approval': 'high', 'Repaired code review': 'high',
            'Held by operator': 'medium', 'Publish or merge': 'normal', 'Merge': 'normal'}


def queue(home, repo=None):
    """The human gate: the same items `inbox` lists, with category and priority."""
    from autopilot import inbox, plan_round, policy_notes
    from runtime import attempt_limit
    c = _config(repo) or {}
    with _ledger(home) as con:
        rows = _rows(con)
        table = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='repair_requests'").fetchone()
        for row in rows:
            row['repaired'] = bool(table and row['head_sha'] and con.execute(
                'SELECT 1 FROM repair_requests WHERE ticket_id=?', (row['id'],)).fetchone())
    memory = _memory(home)
    _, escalations = plan_round(rows, json.loads(json.dumps(memory)), attempt_limit=attempt_limit(c),
                                can_repair=c.get('repair_policy') is not None, publish=False)
    by_id = {r['id']: r for r in rows}
    items = []
    for item in inbox(rows, escalations, {}, policy_notes(rows, memory)):
        row = by_id[item['ticket']]
        category = CATEGORY.get(item['need'], item['need'])
        risk = (row['review_json'] or {}).get('risk') or {}
        items.append({**item, 'category': category, 'priority': PRIORITY.get(category, 'normal'),
                      'title': row['ticket']['title'], 'role': row['ticket']['role'], 'risk': risk.get('level'),
                      'head': row['head_sha'], 'attempts': row['attempts'], 'updated': row['updated']})
    order = ['critical', 'high', 'medium', 'normal']
    items.sort(key=lambda i: (order.index(i['priority']), -(i['updated'] or 0)))
    return {'items': items}


def _git(repo, *args):
    p = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=30)
    return p.stdout if p.returncode == 0 else ''


def _tail(path):
    try:
        data = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None
    return data[-TAIL:]


def commands(row, repo):
    """Exact CLI commands a person may run for this ticket ({reviewer}/{note}/{reason} are filled by the UI)."""
    base = ['python', 'factory.py']
    target = ['--repo', str(repo), '--ticket', row['id']]
    out = {}
    risk = (row['review_json'] or {}).get('risk') or {}
    if row['state'] == 'AWAITING_HUMAN' and row['head_sha'] and risk.get('digest'):
        out['approve'] = base + ['approve', *target, '--head', row['head_sha'], '--risk-digest', risk['digest'],
                                 '--reviewer', '{reviewer}', '--note', '{note}']
    if row['state'] in ('PENDING', 'BLOCKED', 'READY', 'AWAITING_HUMAN'):
        out['reject'] = base + ['reject', *target]
        if row['hold_reason'] is None:
            out['hold'] = base + ['hold', *target, '--hold-version', str(row['hold_version']), '--reason', '{reason}']
    if row['hold_reason'] is not None:
        out['release'] = base + ['release', *target, '--hold-version', str(row['hold_version']), '--reason', '{reason}']
    if row['state'] == 'BLOCKED':
        out['retry'] = base + ['retry', *target]
    if row['state'] == 'READY' and not row['pr_url']:
        out['publish'] = base + ['publish', *target, '--execute']
    return out


def ticket_detail(home, repo, ticket_id):
    with _ledger(home) as con:
        found = [r for r in _rows(con) if r['id'] == ticket_id]
        if not found:
            raise KeyError(ticket_id)
        row = found[0]
        events = [{'sequence': e['sequence'], 'state': e['state'], 'at': e['at'], 'details': json.loads(e['details'])}
                  for e in con.execute('SELECT * FROM events WHERE ticket_id=? ORDER BY sequence DESC LIMIT 60', (ticket_id,))]
    for e in events:  # keep the payload summary small; full review JSON is returned separately
        e['details'].pop('review_json', None)
    review = row['review_json'] or {}
    lenses = {}
    for name, lens in (review.get('lenses') or {}).items():
        checks = [{'id': c.get('id'), 'counts': c.get('counts'),
                   'negative_control': (c.get('negative_control') or {}).get('counts')}
                  for c in (lens.get('evidence') or {}).get('checks', [])]
        lenses[name] = {'verdict': lens.get('verdict'), 'findings': lens.get('findings', []),
                        'reviewed_head': lens.get('reviewed_head'), 'checks': checks,
                        'acceptance_tests': lens.get('acceptance_tests')}
    risk = review.get('risk') or {}
    head, base = row['head_sha'], row['base_sha']
    diff = {'files': [], 'stat': '', 'patch': '', 'truncated': False}
    if repo is not None and head and base and SHA.fullmatch(head) and SHA.fullmatch(base):
        diff['stat'] = _git(repo, 'diff', '--no-renames', '--stat', base, head)
        diff['files'] = _git(repo, 'diff', '--no-renames', '--name-status', base, head).splitlines()
        patch = _git(repo, 'diff', '--no-renames', base, head)
        diff['truncated'] = len(patch) > DIFF_LIMIT
        diff['patch'] = patch[:DIFF_LIMIT]
    logs = {'directory': None, 'files': [], 'tails': {}}
    if row['worktree']:
        directory = Path(home) / 'logs' / Path(row['worktree']).name
        if directory.is_dir():
            logs['directory'] = str(directory)
            files = sorted(p for p in directory.rglob('*') if p.is_file() and not p.is_symlink())
            logs['files'] = [{'name': str(p.relative_to(directory)), 'bytes': p.stat().st_size} for p in files[:400]]
            for name in ('builder.log', 'builder-prompt.txt', 'risk.log'):
                if (directory / name).is_file():
                    logs['tails'][name] = _tail(directory / name)
            for p in directory.glob('review-*.log'):
                logs['tails'][p.name] = _tail(p)
    return {
        'id': row['id'], 'state': row['state'], 'ticket': row['ticket'], 'attempts': row['attempts'],
        'head': head, 'base': base, 'branch': row['branch'], 'worktree': row['worktree'], 'error': row['error'],
        'pr_url': row['pr_url'], 'hold_reason': row['hold_reason'], 'hold_version': row['hold_version'],
        'review': {'verdict': review.get('verdict'), 'lenses': lenses},
        'risk': {'level': risk.get('level'), 'requires_human': risk.get('requires_human'),
                 'assessor_requested_human': (risk.get('assessment') or {}).get('requires_human'),
                 'rationale': (risk.get('assessment') or {}).get('rationale'), 'digest': risk.get('digest')} if risk else None,
        'approval': review.get('human_approval'),
        'diff': diff, 'logs': logs, 'events': events, 'autopilot': _journal(home, ticket_id),
        'commands': commands(row, repo) if repo is not None else {},
        'not_instrumented': NOT_INSTRUMENTED,
    }


# Visual lifecycle for the assembly line. Ledger state is always shown too;
# this only groups states for colour.
PHASE = {'PENDING': 'pending', 'RUNNING': 'in_progress', 'REVIEWING': 'in_progress',
         'AWAITING_HUMAN': 'blocked', 'BLOCKED': 'blocked', 'READY': 'done', 'MERGED': 'done', 'REJECTED': 'failed'}


def _layers(nodes):
    """Longest-path depth from the roots. Dependencies the ledger does not hold sit at depth 0."""
    depth, visiting = {}, set()

    def visit(tid):
        if tid in depth:
            return depth[tid]
        if tid in visiting:  # records.py refuses cycles; stay total on a corrupt ledger anyway
            return 0
        visiting.add(tid)
        deps = [d for d in nodes[tid]['depends_on'] if d in nodes]
        depth[tid] = 1 + max(map(visit, deps)) if deps else 0
        visiting.discard(tid)
        return depth[tid]
    for tid in nodes:
        visit(tid)
    return depth


def graph(home, repo=None):
    """The ticket DAG with ledger state and the agent that holds each ticket now."""
    c = _config(repo)
    commands = (c or {}).get('commands', {})
    with _ledger(home) as con:
        rows = _rows(con)
    waiting_on_human = {i['ticket']: i for i in queue(home, repo)['items']}
    states = {r['id']: r['state'] for r in rows}
    try:
        from dispatch import builder_key
    except ImportError:  # pragma: no cover
        builder_key = None
    nodes = {}
    for row in rows:
        t, state, review = row['ticket'], row['state'], row['review_json'] or {}
        builder = None
        if c is not None and builder_key is not None:
            try:
                builder = builder_key(c, t)
            except Exception:  # noqa: BLE001 - a ticket the current config cannot route still shows
                builder = None
        reviewers = sorted({_reviewer_key(commands, t, lens) for lens in (review.get('lenses') or {})})
        touched = [k for k in [builder, *reviewers, 'risk_assessor' if review.get('risk') else None] if k]
        unmet = [d for d in t.get('depends_on', []) if states.get(d) != 'MERGED']
        gate = waiting_on_human.get(row['id'])
        if gate or row.get('hold_reason') is not None:
            holder = {'kind': 'human', 'key': 'human', 'reason': gate['need'] if gate else 'release hold'}
        elif state == 'RUNNING':
            holder = {'kind': 'builder', 'key': builder or 'builder', 'reason': 'building in worktree'}
        elif state == 'REVIEWING':
            holder = {'kind': 'reviewer', 'key': ','.join(reviewers) or 'reviewers', 'reason': 'review lenses and risk'}
        elif state == 'PENDING':
            holder = {'kind': 'controller', 'key': 'controller',
                      'reason': 'waits for merge of ' + ', '.join(unmet) if unmet else 'ready to dispatch'}
        elif state in ('BLOCKED', 'READY'):
            holder = {'kind': 'autopilot', 'key': 'autopilot', 'reason': 'retry or repair' if state == 'BLOCKED' else 'publish'}
        else:
            holder = None
        verdicts = {lens: v.get('verdict') for lens, v in (review.get('lenses') or {}).items()}
        nodes[row['id']] = {
            'id': row['id'], 'title': t['title'], 'role': t.get('role'), 'state': state,
            'phase': 'blocked' if row.get('hold_reason') is not None and state not in ('MERGED', 'REJECTED') else PHASE.get(state, 'pending'),
            'depends_on': list(t.get('depends_on', [])), 'unmet': unmet, 'attempts': row['attempts'],
            'head': row['head_sha'], 'risk': (review.get('risk') or {}).get('level'), 'verdicts': verdicts,
            'held': row.get('hold_reason') is not None, 'hold_reason': row.get('hold_reason'), 'pr_url': row['pr_url'], 'error': row['error'], 'updated': row['updated'],
            'holder': holder, 'agents': touched, 'needs_human': row['id'] in waiting_on_human,
        }
    depth = _layers(nodes)
    for tid, node in nodes.items():
        node['layer'] = depth[tid]
    edges = [{'from': d, 'to': tid, 'met': states.get(d) == 'MERGED', 'known': d in nodes}
             for tid, node in nodes.items() for d in node['depends_on']]
    ordered = sorted(nodes.values(), key=lambda n: (n['layer'], n['id']))
    return {'nodes': ordered, 'edges': edges, 'configuration_loaded': c is not None,
            'not_instrumented': NOT_INSTRUMENTED}


SUCCESS, TO_HUMAN, FAILURE = ('READY', 'MERGED'), ('AWAITING_HUMAN',), ('BLOCKED', 'REJECTED')


def _median(values):
    values = sorted(values)
    if not values:
        return None
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2


WINDOWS = {3600: 12, 86400: 24, 604800: 28}  # seconds -> bucket count (5 min, 1 h, 6 h)


def floor(home, repo=None, now=None, window=86400, buckets=None):
    """Factory Floor metrics, derived only from ledger state changes.

    A state change is an event whose state differs from the ticket's previous
    event: holds, repair receipts and re-records do not count. Durations are
    medians over tickets whose closing transition falls inside the window.
    """
    import time as _time
    if window not in WINDOWS:
        raise ValueError('window must be one of ' + ', '.join(map(str, WINDOWS)))
    buckets = buckets or WINDOWS[window]
    now = _time.time() if now is None else now
    start = now - window
    step = window / buckets
    with _ledger(home) as con:
        rows = _rows(con)
        events = [dict(r) for r in con.execute('SELECT sequence,ticket_id,state,at FROM events ORDER BY sequence')]
    titles = {r['id']: r['ticket']['title'] for r in rows}
    last, first_seen, changes = {}, {}, []
    for e in events:
        tid = e['ticket_id']
        first_seen.setdefault(tid, e['at'])
        if last.get(tid) != e['state']:
            changes.append({**e, 'previous': last.get(tid)})
        last[tid] = e['state']

    series = [{'start': start + i * step, 'passed': 0, 'to_human': 0, 'failed': 0} for i in range(buckets)]
    ready_in_window, merged_in_window, failed_in_window = set(), set(), set()
    lead, merge_wait, human_wait = [], [], []
    first_ready, blocked_before_ready, ready_at, waiting_since = {}, set(), {}, {}
    for c in changes:
        tid, state, at = c['ticket_id'], c['state'], c['at']
        inside = start <= at <= now
        if inside:
            bucket = series[min(buckets - 1, int((at - start) // step))]
            if state in SUCCESS:
                bucket['passed'] += 1
            elif state in TO_HUMAN:
                bucket['to_human'] += 1
            elif state in FAILURE:
                bucket['failed'] += 1
        if state == 'BLOCKED' and tid not in first_ready:
            blocked_before_ready.add(tid)
        if c['previous'] == 'AWAITING_HUMAN' and tid in waiting_since:
            if inside:
                human_wait.append(at - waiting_since[tid])
            waiting_since.pop(tid)
        if state == 'AWAITING_HUMAN':
            waiting_since[tid] = at
        if state == 'READY':
            ready_at[tid] = at
            if tid not in first_ready:
                first_ready[tid] = at
                if inside:
                    lead.append(at - first_seen[tid])
            if inside:
                ready_in_window.add(tid)
        if state == 'MERGED' and inside:
            merged_in_window.add(tid)
            if tid in ready_at:
                merge_wait.append(at - ready_at[tid])
        if state in FAILURE and inside:
            failed_in_window.add(tid)

    first_pass = [tid for tid in ready_in_window if tid not in blocked_before_ready]
    open_waits = [now - since for tid, since in waiting_since.items() if last.get(tid) == 'AWAITING_HUMAN']
    wip = {}
    for r in rows:
        key = 'HELD' if r.get('hold_reason') is not None and r['state'] not in ('MERGED', 'REJECTED') else r['state']
        wip[key] = wip.get(key, 0) + 1
    journal = _journal(home, limit=1)
    recent = [{'sequence': e['sequence'], 'ticket': e['ticket_id'], 'title': titles.get(e['ticket_id']),
               'state': e['state'], 'previous': e['previous'], 'at': e['at']} for e in changes[-14:]][::-1]
    return {
        'now': now, 'window_seconds': window, 'bucket_seconds': step,
        'heartbeat': {
            'last_event_at': events[-1]['at'] if events else None,
            'controller_active': (Path(home) / 'coordinator.lock').exists(),
            'autopilot_active': (Path(home) / 'autopilot.lock').exists(),
            'autopilot_last': {k: journal[-1].get(k) for k in ('at', 'event', 'reason', 'rounds', 'action', 'ticket')} if journal else None,
        },
        'throughput': {
            'ready': len(ready_in_window), 'merged': len(merged_in_window), 'failed': len(failed_in_window),
            'first_pass': len(first_pass),
            'median_lead_seconds': _median(lead), 'lead_samples': len(lead),
            'median_merge_wait_seconds': _median(merge_wait), 'merge_samples': len(merge_wait),
            'median_human_wait_seconds': _median(human_wait), 'human_wait_samples': len(human_wait),
        },
        'waiting_on_human': {'count': len(queue(home, repo)['items']),
                             'oldest_seconds': max(open_waits) if open_waits else None},
        'wip': wip, 'total_tickets': len(rows), 'series': series, 'recent': recent,
        'not_instrumented': NOT_INSTRUMENTED,
    }
