"""Read-only data for the Control Plane: agent roster, human-gate queue, ticket detail.

Everything here is derived from recorded state (ledger, committed config, retained
logs, Git objects and the autopilot journal). Nothing is estimated or invented:
data the factory does not record is reported as not instrumented. No function in
this module changes a ticket, a file or a ref.
"""
from __future__ import annotations
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess

from records import is_ticket_subject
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
    if key in ('risk_assessor', 'planner'):
        return key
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


def _lock_live(home, name):
    """A lock file whose recorded owner is a running process on this host."""
    import socket
    from runtime import alive
    try:
        owner = json.loads((Path(home) / name).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return (Path(home) / name).exists()  # present but unreadable: being written, so treat it as live
    if not isinstance(owner, dict):
        return True
    if owner.get('host') not in (None, socket.gethostname()):
        return True  # another host's process cannot be probed from here
    return alive(owner.get('pid'))


def _in_flight_owned(home):
    """True while a live factory or autopilot process owns RUNNING/REVIEWING tickets."""
    return _lock_live(home, 'coordinator.lock') or _lock_live(home, 'autopilot.lock')


def _review_lenses(repo, c, row):
    """Lenses that review (or reviewed) this ticket: recorded ones, else what the policy selects for its diff."""
    recorded = (row['review_json'] or {}).get('lenses')
    if recorded:
        return list(recorded)
    if row['state'] != 'REVIEWING' or c is None:
        return []
    import review_policy
    head, files = row['head_sha'], []
    if repo is not None and head and SHA.fullmatch(head):
        files = _git(repo, 'diff', '--no-renames', '--name-only', head + '^', head).split()
    if not files:
        files = list(row['ticket'].get('paths', []))
    try:
        return review_policy.lenses(c.get('review_policy', {}), files)
    except Exception:  # noqa: BLE001 - an invalid policy shows no lenses rather than failing the view
        return []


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


def _planner_runs(con):
    """Each counted planner run, oldest first, from the goal events the planner records. A run that recorded
    `planner_failed` failed; any other run ran (its proposals, if any, carry its run number)."""
    if not _table(con, 'goals'):
        return []
    runs = {}
    for e in con.execute("SELECT ticket_id, at, details FROM events WHERE ticket_id LIKE 'goal:%' ORDER BY sequence"):
        details = json.loads(e['details'])
        action, key = details.get('action'), (e['ticket_id'].split(':', 1)[1], details.get('run'))
        if action == 'planner_run':
            runs[key] = {'goal': key[0], 'run': key[1], 'at': e['at'], 'outcome': 'ran', 'error': None, 'proposals': []}
        elif action == 'planner_failed' and key in runs:
            runs[key].update(outcome='failed', error=details.get('error'))
    if _table(con, 'proposals'):
        for r in con.execute('SELECT id, goal_id, run FROM proposals ORDER BY id'):
            if (r['goal_id'], r['run']) in runs:
                runs[(r['goal_id'], r['run'])]['proposals'].append(r['id'])
    return list(runs.values())


def roster(home, repo=None):
    """Which agent role/route each ticket is assigned to, and what is active now."""
    c = _config(repo)
    with _ledger(home) as con:
        rows = _rows(con)
        runs = _planner_runs(con)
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
        lenses = _review_lenses(repo, c, row)
        for lens in lenses:
            key = _reviewer_key(commands, t, lens)
            if key in agents:
                agents[key]['assigned'].append(row['id'])
                if state == 'REVIEWING' and row['id'] not in agents[key]['active']:
                    agents[key]['active'].append(row['id'])
        if (state == 'REVIEWING' and 'risk_assessor' in agents
                and ((c or {}).get('review_policy') or {}).get('risk') is not None):
            agents['risk_assessor']['active'].append(row['id'])
        if review.get('risk') and 'risk_assessor' in agents:
            agents['risk_assessor']['assigned'].append(row['id'])
    if runs or 'planner' in agents:
        planner = agents.setdefault('planner', {'key': 'planner', 'kind': 'planner', 'provider': 'not configured',
                                                'model': None, 'effort': None, 'active': [], 'assigned': []})
        planner['runs'] = runs
        planner['assigned'] = [r['goal'] for r in runs]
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
            'publish or merge': 'Publish or merge', 'review repaired candidate, then publish': 'Repaired code review',
            'rebuild against current base': 'Rebuild', 'record merge': 'Record merge',
            'fix the base checkout or commit/revert the configuration': 'Fix base or config',
            'approve plan': 'Plan approval', 'confirm goal complete': 'Confirm goal complete',
            'planner failed': 'Planner failure', 'planner unavailable': 'Planner failure',
            'context breaker open': 'Context breaker',
            'planner idle': 'Planner idle'}
PRIORITY = {'Escalated failure': 'critical', 'Risk approval': 'high', 'Repaired code review': 'high',
            'Held by operator': 'medium', 'Publish or merge': 'normal', 'Merge': 'normal',
            'Rebuild': 'normal', 'Record merge': 'normal', 'Fix base or config': 'high',
            'Plan approval': 'high', 'Confirm goal complete': 'normal', 'Planner failure': 'high',
            'Planner idle': 'normal', 'Context breaker': 'high'}


def queue(home, repo=None):
    """The human gate: the same items `inbox` lists, with category and priority."""
    from autopilot import inbox, plan_round, planning_items, policy_notes
    from context_window import inbox_items
    from runtime import attempt_limit
    c = _config(repo) or {}
    with _ledger(home) as con:
        rows = _rows(con)
        table = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='repair_requests'").fetchone()
        for row in rows:
            row['repaired'] = bool(table and row['head_sha'] and con.execute(
                'SELECT 1 FROM repair_requests WHERE ticket_id=?', (row['id'],)).fetchone())
        planning = planning_items(con, _config(repo))
        context = inbox_items(con, c)
    if repo is not None:
        currency(repo, c, rows)
    memory = _memory(home)
    _, escalations = plan_round(rows, json.loads(json.dumps(memory)), attempt_limit=attempt_limit(c),
                                can_repair=c.get('repair_policy') is not None, publish=False)
    if _in_flight_owned(home):
        # plan_round assumes no live step; while one owns the lock, in-flight tickets are being worked on.
        for row in rows:
            if row['state'] in ('RUNNING', 'REVIEWING') and row.get('hold_reason') is None:
                escalations.pop(row['id'], None)
    by_id = {r['id']: r for r in rows}
    items = []
    for item in inbox(rows, escalations, {}, policy_notes(rows, memory), planning, context):
        if 'subject' in item:  # a goal or proposal decision, not a ticket
            category = CATEGORY.get(item['need'], item['need'])
            items.append({**item, 'category': category, 'priority': PRIORITY.get(category, 'normal'),
                          'role': None, 'risk': None, 'head': None, 'attempts': None})
            continue
        row = by_id[item['ticket']]
        category = CATEGORY.get(item['need'], item['need'])
        risk = (row['review_json'] or {}).get('risk') or {}
        items.append({**item, 'category': category, 'priority': PRIORITY.get(category, 'normal'),
                      'title': row['ticket']['title'], 'role': row['ticket']['role'], 'risk': risk.get('level'),
                      'head': row['head_sha'], 'attempts': row['attempts'], 'updated': row['updated']})
    for item in items:
        # One ticket can need several decisions at once (an open breaker and a risk review): the
        # console selects by this key, never by ticket alone.
        item['key'] = f"{item['ticket']}:{item['need']}"
    order = ['critical', 'high', 'medium', 'normal']
    items.sort(key=lambda i: (order.index(i['priority']), -(i['updated'] or 0)))
    out = {'items': items}
    if repo is not None and c.get('base_ref'):
        # Kept apart from ticket items, which the console renders as tickets.
        from autopilot import memory_inbox
        out['memory'] = memory_inbox(repo, home, c)
    return out


def memory(home):
    """Project memories in every status, with integrity problems (read-only)."""
    import project_memory
    if not project_memory.root(home).is_dir():
        return {'memories': []}
    return {'memories': project_memory.listing(home)}


def _git(repo, *args):
    p = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=30)
    return p.stdout if p.returncode == 0 else ''


def _tail(path):
    """The last TAIL characters of a text file, reading at most 4*TAIL bytes from its end (review 4.8).

    UTF-8 needs at most four bytes a character, so the bounded read still holds TAIL characters;
    a character cut at the read's start decodes as a replacement that the final slice drops.
    """
    try:
        with path.open('rb') as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - 4 * TAIL))
            data = handle.read().decode('utf-8', errors='replace')
    except OSError:
        return None
    # Universal newlines, as read_text gave before.
    return data.replace('\r\n', '\n').replace('\r', '\n')[-TAIL:]


def commands(row, repo):
    """Exact CLI commands a person may run for this ticket ({reviewer}/{note}/{reason} are filled by the UI)."""
    base = ['python', 'factory.py']
    target = ['--repo', str(repo), '--ticket', row['id']]
    from autopilot import setup_blocked, stale
    out = {}
    # Both need verification_error from currency(): a candidate that no longer verifies is not approvable or
    # publishable, and refresh only helps a stale one (not a base checkout or configuration problem).
    unverifiable = stale(row) or setup_blocked(row)
    risk = (row['review_json'] or {}).get('risk') or {}
    if row['state'] == 'AWAITING_HUMAN' and row['head_sha'] and risk.get('digest') and not unverifiable:
        out['approve'] = base + ['approve', *target, '--head', row['head_sha'], '--risk-digest', risk['digest'],
                                 '--reviewer', '{reviewer}', '--note', '{note}']
    if row['state'] in ('PENDING', 'BLOCKED', 'READY', 'AWAITING_HUMAN'):
        out['reject'] = base + ['reject', *target, '--expect-head', row['head_sha'] or 'none', '--reason', '{reason}']
        if row['hold_reason'] is None:
            out['hold'] = base + ['hold', *target, '--hold-version', str(row['hold_version']), '--reason', '{reason}']
    if row['hold_reason'] is not None:
        out['release'] = base + ['release', *target, '--hold-version', str(row['hold_version']), '--reason', '{reason}']
    if row['state'] == 'BLOCKED':
        out['retry'] = base + ['retry', *target]
    if stale(row):
        if row['hold_reason'] is None:  # refresh refuses a held ticket
            out['refresh'] = base + ['refresh', *target]
    elif row['state'] == 'READY' and not row['pr_url'] and not unverifiable:
        out['publish'] = base + ['publish', *target, '--execute']
    return out


def currency(repo, c, rows):
    """Add status' verification_current and verification_error to READY/AWAITING_HUMAN rows (read-only checks)."""
    from evidence import candidate_currency
    try:
        base = _git(repo, 'rev-parse', c['base_ref']).strip() or None if c else None
    except Exception:  # noqa: BLE001 - a missing base hides nothing recorded
        base = None
    for row in rows:
        row['verification_current'], row['verification_error'], row['current_base'] = False, None, base
        # A row with a draft PR is merged or closed through GitHub; nothing here depends on its currency,
        # and verifying it on every poll only adds Git processes in the operator's checkout.
        if c and row['state'] in ('READY', 'AWAITING_HUMAN') and not row.get('pr_url'):
            row['verification_current'], row['verification_error'] = candidate_currency(repo, c, row)


def _table(con, name):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _records(con, table, column, value):
    """Rows of an optional table for one ticket or goal; an old ledger without the table has none."""
    if not _table(con, table):
        return []
    return [dict(r) for r in con.execute(f'SELECT * FROM {table} WHERE {column}=? ORDER BY id', (value,))]


def _goal_tickets(con, goal_id):
    out = []
    for r in con.execute('SELECT id, ticket, state, attempts FROM tickets ORDER BY id'):
        t = json.loads(r['ticket'])
        if t.get('goal') == goal_id:
            out.append({'id': r['id'], 'title': t.get('title'), 'state': r['state'], 'attempts': r['attempts']})
    return out


def _goal_proposals(con, goal_id):
    """A goal's proposals, oldest first; an old ledger without the table has none."""
    if not _table(con, 'proposals'):
        return []
    out = []
    for r in con.execute('SELECT * FROM proposals WHERE goal_id=? ORDER BY created, id', (goal_id,)):
        p = dict(r)
        try:
            p['ticket'], p['derived_from'] = json.loads(p.pop('ticket_json')), json.loads(p['derived_from'])
        except ValueError:
            p['ticket'], p['derived_from'] = None, []
        out.append(p)
    return out


GOAL_ACTIONS = {'OPEN': ('replan', 'abandon'), 'COMPLETE_PROPOSED': ('close', 'reopen', 'abandon')}


def _decision(kind, action, repo, flag, ident):
    """A person's goal or proposal decision ({reviewer}/{note} are filled by the UI)."""
    return ['python', 'factory.py', kind, action, '--repo', str(repo), flag, ident,
            '--reviewer', '{reviewer}', '--note', '{note}']


def _ticket_errors(con, ids):
    """State and last error of the tickets a proposal supersedes, so the owner sees what it replaces."""
    out = []
    for tid in ids:
        r = con.execute('SELECT id, ticket, state, error FROM tickets WHERE id=?', (tid,)).fetchone()
        if r is not None:
            out.append({'id': r['id'], 'title': json.loads(r['ticket']).get('title'), 'state': r['state'], 'error': r['error']})
    return out


# A row id the planner may name: ASCII digits that fit SQLite's 64-bit INTEGER. Anything else reads as not found.
ROW_ID = re.compile(r'[0-9]{1,18}')
DERIVED_COLUMNS = {
    'asset': ('assets', ('id', 'goal_id', 'ticket_id', 'kind', 'name', 'path', 'source', 'status')),
    'exploration': ('exploration', ('id', 'goal_id', 'ticket_id', 'attempt', 'outcome', 'verdict', 'fingerprint', 'summary')),
}


def _derived(con, refs):
    """Each derived_from reference of a proposal with the exact row it names: asset:<id>, exploration:<id> or
    ticket:<id>. An unknown kind, a malformed id or a missing row reads as not found. Read-only."""
    out = []
    for ref in refs if isinstance(refs, list) else []:
        text = ref if isinstance(ref, str) else json.dumps(ref)
        kind, sep, ident = text.partition(':')
        entry = {'ref': text, 'kind': kind if sep else None, 'id': ident if sep else text, 'found': False, 'record': None}
        row = None
        if sep and kind in DERIVED_COLUMNS and ROW_ID.fullmatch(ident) and _table(con, DERIVED_COLUMNS[kind][0]):
            table, columns = DERIVED_COLUMNS[kind]
            row = con.execute(f'SELECT {", ".join(columns)} FROM {table} WHERE id=?', (int(ident),)).fetchone()
            row = dict(row) if row is not None else None
        elif sep and kind == 'ticket':
            r = con.execute('SELECT id, ticket, state FROM tickets WHERE id=?', (ident,)).fetchone()
            if r is not None:
                try:
                    t = json.loads(r['ticket'])
                except ValueError:
                    t = {}
                t = t if isinstance(t, dict) else {}
                row = {'id': r['id'], 'title': t.get('title'), 'state': r['state'], 'goal': t.get('goal')}
        if row is not None:
            entry.update(found=True, record=row)
        out.append(entry)
    return out


def goal_detail(home, repo, goal_id):
    with _ledger(home) as con:
        row = con.execute('SELECT * FROM goals WHERE id=?', (goal_id,)).fetchone() if _table(con, 'goals') else None
        if row is None:
            raise KeyError(goal_id)
        proposals = _goal_proposals(con, goal_id)
        for p in proposals:
            p['commands'] = ({a: _decision('proposal', a, repo, '--id', p['id']) for a in ('approve', 'reject')}
                             if p['state'] == 'PROPOSED' else {})
            old = p['ticket'].get('supersedes') if isinstance(p['ticket'], dict) else None
            p['supersedes'] = _ticket_errors(con, [t for t in old if isinstance(t, str)] if isinstance(old, list) else [])
            p['derived'] = _derived(con, p['derived_from'])
        return {'id': row['id'], 'goal': json.loads(row['goal_json']), 'state': row['state'],
                'planner_runs': row['planner_runs'], 'last_digest': row['last_digest'],
                'tickets': _goal_tickets(con, goal_id),
                'assets': _records(con, 'assets', 'goal_id', goal_id),
                'exploration': _records(con, 'exploration', 'goal_id', goal_id),
                'proposals': proposals,
                'commands': {a: _decision('goal', a, repo, '--goal', goal_id) for a in GOAL_ACTIONS.get(row['state'], ())}}


def goals(home, repo=None):
    with _ledger(home) as con:
        if not _table(con, 'goals'):
            return {'goals': []}
        return {'goals': [{'id': r['id'], 'state': r['state'], 'planner_runs': r['planner_runs'],
                           'goal': json.loads(r['goal_json'])}
                          for r in con.execute('SELECT * FROM goals ORDER BY created DESC, id')]}


def ticket_detail(home, repo, ticket_id):
    with _ledger(home) as con:
        found = [r for r in _rows(con) if r['id'] == ticket_id]
        if not found:
            raise KeyError(ticket_id)
        row = found[0]
        events = [{'sequence': e['sequence'], 'state': e['state'], 'at': e['at'], 'details': json.loads(e['details'])}
                  for e in con.execute('SELECT * FROM events WHERE ticket_id=? ORDER BY sequence DESC LIMIT 60', (ticket_id,))]
        from context_window import boundaries, breaker_state, settings as context_settings
        context = {'breaker': breaker_state(con, ticket_id, context_settings(_config(repo) or {}, None)['breaker_failures']),
                   'boundaries': boundaries(con, ticket_id)}
        assets = _records(con, 'assets', 'ticket_id', ticket_id)
        exploration = _records(con, 'exploration', 'ticket_id', ticket_id)
        try:
            handoff = json.loads(row['handoff_json']) if row.get('handoff_json') else None
        except ValueError:
            handoff = None
    if repo is not None:
        currency(repo, _config(repo), [row])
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
        if directory.is_dir() and not directory.is_symlink():  # never follow a link out of the logs directory
            logs['directory'] = str(directory)
            import os
            files = sorted(Path(root) / name for root, _, names in os.walk(directory)  # os.walk never follows links
                           for name in names if not (Path(root) / name).is_symlink() and (Path(root) / name).is_file())
            logs['files'] = [{'name': str(p.relative_to(directory)), 'bytes': p.stat().st_size} for p in files[:400]]
            for name in ('builder.log', 'builder-prompt.txt', 'builder-retry.log', 'risk.log'):
                if (directory / name).is_file() and not (directory / name).is_symlink():
                    logs['tails'][name] = _tail(directory / name)
            for p in sorted(directory.glob('review-*.log')) + sorted(directory.glob('compactor-*.log')):
                if p.is_file() and not p.is_symlink():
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
        'handoff': handoff, 'assets': assets, 'exploration': exploration,
        'context': context, 'diff': diff, 'logs': logs, 'events': events, 'autopilot': _journal(home, ticket_id),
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
        goal_rows = [dict(r) for r in con.execute('SELECT * FROM goals ORDER BY created, id')] if _table(con, 'goals') else []
        pending = [p for g in goal_rows if g['state'] == 'OPEN'
                   for p in _goal_proposals(con, g['id']) if p['state'] == 'PROPOSED']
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
        reviewers = sorted({_reviewer_key(commands, t, lens) for lens in _review_lenses(repo, c, row)})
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
            'goal': t.get('goal'),
        }
    # Pending proposals are drawn beside their goal's tickets; they are not tickets until the owner approves.
    proposals = {}
    for p in pending:
        t = p['ticket'] if isinstance(p['ticket'], dict) else {}
        deps = [d for d in t.get('depends_on', []) if isinstance(d, str)]
        proposals[p['id']] = {'id': p['id'], 'kind': 'proposal', 'goal': p['goal_id'], 'state': p['state'],
                              'title': t.get('title'), 'role': t.get('role'), 'depends_on': deps,
                              'rationale': p['rationale'], 'run': p['run'], 'created': p['created']}
    depth = _layers({**proposals, **nodes})
    for tid, node in [*nodes.items(), *proposals.items()]:
        node['layer'] = depth[tid]
    edges = [{'from': d, 'to': tid, 'met': states.get(d) == 'MERGED', 'known': d in nodes}
             for tid, node in nodes.items() for d in node['depends_on']]
    edges += [{'from': d, 'to': pid, 'met': states.get(d) == 'MERGED', 'known': d in nodes or d in proposals,
               'proposed': True} for pid, p in proposals.items() for d in p['depends_on']]
    goal_list = [{'id': g['id'], 'state': g['state'], 'objective': json.loads(g['goal_json']).get('objective'),
                  'planner_runs': g['planner_runs'],
                  'tickets': sorted(tid for tid, n in nodes.items() if n['goal'] == g['id']),
                  'proposals': sorted(pid for pid, p in proposals.items() if p['goal'] == g['id'])}
                 for g in goal_rows]
    ordered = sorted(nodes.values(), key=lambda n: (n['layer'], n['id']))
    return {'nodes': ordered, 'edges': edges, 'goals': goal_list,
            'proposals': sorted(proposals.values(), key=lambda n: (n['layer'], n['id'])),
            'configuration_loaded': c is not None, 'not_instrumented': NOT_INSTRUMENTED}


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
        events = [dict(r) for r in con.execute('SELECT sequence,ticket_id,state,at FROM events ORDER BY sequence')
                  if is_ticket_subject(r['ticket_id'])]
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


# ---- Ledger & audit -------------------------------------------------------

HUMAN_ACTIONS = ('hold', 'release')
BIG_FIELDS = ('review_json', 'checks_json')


def _short(sha):
    return sha[:10] if isinstance(sha, str) and SHA.fullmatch(sha) else sha


def _decode(value):
    try:
        return json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return None


def _describe(event, previous_state):
    """Event type, actor and a one-line summary, derived only from recorded fields."""
    d, state = event['details'], event['state']
    action = d.get('action')
    review = _decode(d.get('review_json')) or {}
    approval = review.get('human_approval') if isinstance(review, dict) else None
    if action == 'add':
        sup = d.get('supersedes') or []
        return 'add', 'coordinator', 'ticket added' + (f"; supersedes {', '.join(sup)}" if sup else '')
    if action == 'superseded':
        return 'superseded', 'coordinator', f"superseded by {d.get('by')}"
    if action == 'link_issue':
        return 'link_issue', 'coordinator', f"linked {d.get('url')}"
    if action == 'builder_routing':
        return 'routing', 'controller', f"routed to builder {d.get('command')}"
    if action in HUMAN_ACTIONS:
        return action, 'operator', f"{action}: {d.get('reason') or d.get('hold_reason') or ''}".strip()
    if action == 'repair':
        return 'repair', 'controller', f"repair requested for {_short(d.get('head'))}"
    if action == 'retry':
        return 'retry', 'controller', f"retry after {d.get('attempts_used')} attempt(s)"
    if action == 'recover':
        return 'recover', 'controller', f"recovered stale {d.get('from')} task"
    if action == 'ancestry':
        return 'merge' if state == 'MERGED' else 'unmerge', 'git', f"candidate {'found in' if state == 'MERGED' else 'no longer in'} {d.get('base')}"
    if approval and previous_state == 'AWAITING_HUMAN' and state == 'READY':
        who = 'policy' if approval.get('decided_by') == 'policy' else 'human:' + str(approval.get('reviewer'))
        return 'approve', who, f"approved {_short(approval.get('head'))}: {approval.get('note', '')}"
    if state == 'RUNNING' and 'attempts' in d:
        return 'dispatch', 'controller', f"attempt {d['attempts']} in {d.get('branch')}"
    if state == 'REVIEWING' and d.get('head_sha'):
        return 'candidate', 'builder', f"candidate {_short(d['head_sha'])} submitted"
    if state in ('READY', 'AWAITING_HUMAN', 'BLOCKED') and (review or d.get('checks_json') or 'error' in d):
        lenses = review.get('lenses') or {} if isinstance(review, dict) else {}
        risk = (review.get('risk') or {}).get('level') if isinstance(review, dict) else None
        parts = [f"verdict {review.get('verdict')}"] if isinstance(review, dict) and review.get('verdict') else []
        if risk:
            parts.append(f'risk {risk}')
        if d.get('error') and not str(d['error']).startswith('Review verdict'):
            parts.append(str(d['error'])[:160])
        actor = 'reviewers:' + ','.join(sorted(lenses)) if lenses else 'controller'
        return 'review', actor, '; '.join(parts) or f'moved to {state}'
    if d.get('error'):
        return 'error', 'controller', str(d['error'])[:160]
    return 'transition', 'controller', f"{previous_state or '—'} → {state}"


def _audit_rows(con):
    rows, last = [], {}
    for r in con.execute('SELECT sequence,ticket_id,state,at,details FROM events ORDER BY sequence'):
        details = _decode(r['details'])
        event = {'sequence': r['sequence'], 'ticket': r['ticket_id'], 'state': r['state'], 'at': r['at'],
                 'details': details if isinstance(details, dict) else {'unparsed': r['details']}, 'raw': r['details']}
        event['previous'] = last.get(r['ticket_id'])
        event['type'], event['actor'], event['summary'] = _describe(event, event['previous'])
        last[r['ticket_id']] = r['state']
        rows.append(event)
    return rows


def _integrity(con, rows):
    """What can be checked about the ledger: four consistency checks plus the hash chain."""
    from ledger_chain import verify
    sequences = [e['sequence'] for e in rows]
    high = con.execute("SELECT seq FROM sqlite_sequence WHERE name='events'").fetchone()
    high = high[0] if high else 0
    expected = set(range(1, (max(sequences + [high]) or 0) + 1))
    missing = sorted(expected - set(sequences))
    backwards = [b['sequence'] for a, b in zip(rows, rows[1:]) if b['at'] < a['at'] - 1]  # >1 s clock step back
    last = {}
    for e in rows:
        last[e['ticket']] = e['state']
    mismatched = [{'ticket': r['id'], 'ticket_state': r['state'], 'last_event_state': last.get(r['id'])}
                  for r in con.execute('SELECT id,state FROM tickets') if last.get(r['id']) != r['state']]
    added = {e['ticket'] for e in rows if e['type'] == 'add'}
    unadded = sorted({r['id'] for r in con.execute('SELECT id FROM tickets')} - added)
    chain = verify(con)
    if chain['status'] == 'sealed':
        chain_detail = f"all {chain['sealed']} events hash-chained"
        if chain['backfilled']:
            chain_detail += f" ({chain['backfilled']} sealed when the chain was adopted)"
    elif chain['status'] == 'empty':
        chain_detail = 'no events yet; each one is sealed as it is recorded'
    elif chain['status'] == 'unsealed':
        chain_detail = ('not sealed yet: this ledger predates the chain, and the next recorded event seals it. '
                        'Until then edits are not detectable')
    else:
        chain_detail = '; '.join(chain['problems'][:3])
    checks = [
        {'id': 'hash_chain', 'ok': chain['ok'], 'pending': chain['status'] in ('empty', 'unsealed'), 'detail': chain_detail},
        {'id': 'sequence_contiguous', 'ok': not missing,
         'detail': 'no deleted events' if not missing else f"{len(missing)} sequence number(s) missing: {missing[:12]}"},
        {'id': 'time_monotonic', 'ok': not backwards,
         'detail': 'timestamps never step back' if not backwards else f"time steps back at {backwards[:12]}"},
        {'id': 'states_match_events', 'ok': not mismatched,
         'detail': 'every ticket state equals its last event' if not mismatched else f"{len(mismatched)} ticket(s) changed without an event"},
        {'id': 'tickets_have_add_event', 'ok': not unadded,
         'detail': 'every ticket has an add event' if not unadded else 'no add event for ' + ', '.join(unadded[:12])},
    ]
    head = chain['head'] or {'sequence': 0, 'hash': ''}
    return {'checks': checks, 'mismatched': mismatched, 'events': len(rows), 'high_water': high,
            'digest': head['hash'], 'digest_through': head['sequence'],
            'tamper_evident': chain['status'] == 'sealed', 'chain': {k: chain[k] for k in ('status', 'sealed', 'backfilled', 'problems')},
            'note': 'Every event carries the hash of the one before it, so editing, deleting or inserting an event '
                    'breaks the chain. Someone able to rewrite the file could recompute every later hash; save the '
                    'head somewhere else and check it with factory.py ledger-verify --expect SEQUENCE:HASH.'}


def audit_event(home, sequence):
    """One event with its full payload, nested JSON fields decoded."""
    with _ledger(home) as con:
        rows = _audit_rows(con)
    for e in rows:
        if e['sequence'] == sequence:
            details = {k: (_decode(v) if k in BIG_FIELDS and _decode(v) is not None else v) for k, v in e['details'].items()}
            return {k: e[k] for k in ('sequence', 'ticket', 'state', 'previous', 'at', 'type', 'actor', 'summary')} | {'details': details}
    raise KeyError(sequence)


def audit(home, repo=None, q=None, ticket=None, kind=None, actor=None, before=None, limit=100):
    """Searchable ledger events, newest first, with facets and integrity checks."""
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError('limit must be between 1 and 500')
    with _ledger(home) as con:
        every = _audit_rows(con)
        integrity = _integrity(con, every)  # the chain and sequence checks cover every subject
        rows = every if ticket else [e for e in every if is_ticket_subject(e['ticket'])]
        titles = {r['id']: json.loads(r['ticket'])['title'] for r in con.execute('SELECT id,ticket FROM tickets')}
    needle = (q or '').strip().lower()

    def keep(e):
        return ((not ticket or e['ticket'] == ticket) and (not kind or e['type'] == kind)
                and (not actor or e['actor'] == actor or e['actor'].startswith(actor + ':'))
                and (not needle or needle in (e['summary'] + ' ' + e['ticket'] + ' ' + e['actor'] + ' '
                                              + e['state'] + ' ' + titles.get(e['ticket'], '') + ' ' + e['raw']).lower()))
    matched = [e for e in reversed(rows) if keep(e)]
    page = [e for e in matched if before is None or e['sequence'] < before][:limit]
    facets = {'type': {}, 'actor': {}, 'ticket': {}}
    for e in rows:
        facets['type'][e['type']] = facets['type'].get(e['type'], 0) + 1
        facets['actor'][e['actor'].split(':')[0]] = facets['actor'].get(e['actor'].split(':')[0], 0) + 1
        facets['ticket'][e['ticket']] = facets['ticket'].get(e['ticket'], 0) + 1
    events = []
    for e in page:
        details = {k: (f'<{len(v) // 1024 + 1} KB: expand the event to load>' if k in BIG_FIELDS and isinstance(v, str) else v)
                   for k, v in e['details'].items()}
        events.append({k: e[k] for k in ('sequence', 'ticket', 'state', 'previous', 'at', 'type', 'actor', 'summary')}
                      | {'title': titles.get(e['ticket']), 'details': details})
    return {'events': events, 'matched': len(matched), 'total': len(rows),
            'next_before': page[-1]['sequence'] if len(page) == limit and matched and page[-1] is not matched[-1] else None,
            'facets': facets, 'integrity': integrity}


def worktrees(home, repo):
    """Each ticket's recorded worktree against what Git and the filesystem hold now."""
    with _ledger(home) as con:
        rows = _rows(con)
    listed, current = {}, {}
    try:
        for line in _git(repo, 'worktree', 'list', '--porcelain').splitlines() + ['']:
            if line.startswith('worktree '):
                current = {'path': line[9:]}
            elif line.startswith('HEAD '):
                current['head'] = line[5:]
            elif line.startswith('branch '):
                current['branch'] = line[7:].removeprefix('refs/heads/')
            elif line.startswith(('prunable', 'locked')):
                current[line.split()[0]] = True
            elif not line and current:
                listed[str(Path(current['path']).resolve())] = current
                current = {}
    except (OSError, subprocess.SubprocessError):
        listed = {}
    with _ledger(home) as con:
        attempts = {}  # branch -> ticket, from every dispatch event, so earlier attempts are attributed
        for r in con.execute("SELECT ticket_id,details FROM events WHERE state='RUNNING'"):
            branch = (_decode(r['details']) or {}).get('branch')
            if branch:
                attempts[branch] = r['ticket_id']
    out, claimed = [], set()
    for row in rows:
        if not row['worktree']:
            continue
        path = str(Path(row['worktree']).resolve())
        claimed.add(path)
        git_entry = listed.get(path)
        exists = Path(path).is_dir()
        head = git_entry.get('head') if git_entry else None
        dirty = None
        if exists and git_entry:
            try:
                dirty = len([l for l in _git(path, 'status', '--porcelain', '--untracked-files=normal').splitlines() if l.strip()])
            except (OSError, subprocess.SubprocessError):
                dirty = None
        active = row['state'] in ('RUNNING', 'REVIEWING')
        if not exists or not git_entry:
            status = 'missing'
        elif git_entry.get('prunable'):
            status = 'prunable'
        elif row['head_sha'] and head and head != row['head_sha'] and not active:
            status = 'drifted'
        elif dirty:
            status = 'dirty'
        else:
            status = 'active' if active else 'retained'
        out.append({'ticket': row['id'], 'title': row['ticket']['title'], 'state': row['state'], 'path': row['worktree'],
                    'branch': row['branch'], 'recorded_head': row['head_sha'], 'worktree_head': head,
                    'exists': exists, 'registered': bool(git_entry), 'dirty_files': dirty, 'status': status})
    repo_root = str(Path(repo).resolve()) if repo else None
    earlier, orphans = [], []
    for p, w in listed.items():
        if p in claimed or p == repo_root:
            continue
        entry = {'path': w['path'], 'branch': w.get('branch'), 'head': w.get('head')}
        if w.get('branch') in attempts:
            earlier.append({**entry, 'ticket': attempts[w['branch']]})
        else:
            orphans.append(entry)
    return {'worktrees': out, 'earlier_attempts': earlier, 'orphans': orphans}


# ---- Agents & sandboxes ---------------------------------------------------

RUN_FILE = re.compile(r'(builder(?:-retry)?|risk|compactor-[0-9]+|review-[a-z0-9_]+(?:-[a-z0-9_]+)*)'
                      r'(\.log|-prompt\.txt|-result\.json)')
RUN_DIR = re.compile(r'[A-Za-z0-9._-]+')
LOG_TAIL = 64_000


def _role_of(prefix):
    if prefix in ('builder', 'builder-retry'):  # builder-retry: the reactive retry after a prompt-too-long
        return 'builder', None
    if prefix.startswith('compactor-'):
        return 'compactor', None
    if prefix == 'risk':
        return 'risk', None
    return 'review', prefix[len('review-'):]


def _result_summary(role, result):
    if not isinstance(result, dict):
        return None, 'unreadable result'
    if role == 'review':
        findings = len(result.get('findings') or [])
        verdict = result.get('verdict')
        return verdict, f"{verdict or 'no verdict'}" + (f", {findings} finding{'s' if findings != 1 else ''}" if findings else '')
    if role == 'risk':
        return result.get('level'), f"risk {result.get('level')}" + ('; asks for a human' if result.get('requires_human') else '')
    return 'DONE', 'candidate written' if result == {} else 'result recorded'


def runs(home, repo=None):
    """Agent runs reconstructed from the retained log directories.

    A run's prompt file is written just before the agent starts and its result
    file when it returns, so file times bound the run. A run without a result
    is running only if its ticket is still in that phase in that directory.
    """
    c = _config(repo)
    commands = (c or {}).get('commands', {})
    with _ledger(home) as con:
        rows = {r['id']: r for r in _rows(con)}
        dirs = {}
        for r in con.execute("SELECT ticket_id,details FROM events WHERE state='RUNNING'"):
            branch = (_decode(r['details']) or {}).get('branch')
            if branch:
                dirs[branch.rsplit('/', 1)[-1]] = r['ticket_id']
    for row in rows.values():
        if row['worktree']:
            dirs[Path(row['worktree']).name] = row['id']
    try:
        from dispatch import builder_key
    except ImportError:  # pragma: no cover
        builder_key = None
    logs = Path(home) / 'logs'
    out = []
    for directory in sorted(logs.iterdir()) if logs.is_dir() else []:
        tid = dirs.get(directory.name)
        if directory.is_symlink() or not directory.is_dir() or tid is None:
            continue  # never follow a link out of the logs directory
        row = rows.get(tid)
        current = bool(row and row['worktree'] and Path(row['worktree']).name == directory.name)
        prefixes = {}
        for f in directory.iterdir():
            m = RUN_FILE.fullmatch(f.name)
            if m and f.is_file() and not f.is_symlink():  # never follow a link out of the log directory
                prefixes.setdefault(m.group(1), {})[m.group(2)] = f
        for prefix, files in prefixes.items():
            role, lens = _role_of(prefix)
            if role == 'builder':
                agent = None
                if c is not None and builder_key is not None and row:
                    try:
                        agent = builder_key(c, row['ticket'])
                    except Exception:  # noqa: BLE001
                        agent = None
                agent = agent or 'builder'
            elif role == 'review':
                agent = _reviewer_key(commands, row['ticket'], lens) if row else 'reviewer'
            elif role == 'compactor':
                agent = 'compactor'
            else:
                agent = 'risk_assessor'
            times = {k: f.stat().st_mtime for k, f in files.items()}
            started = times.get('-prompt.txt', min(times.values()))
            result_file = files.get('-result.json')
            if result_file:
                verdict, summary = _result_summary(role, _decode(result_file.read_text(encoding='utf-8', errors='replace')))
                finished, status = max(times.values()), 'finished'
            else:
                verdict, summary, finished = None, None, None
                phase = 'RUNNING' if role in ('builder', 'compactor') else 'REVIEWING'
                status = 'running' if current and row and row['state'] == phase else 'no_result'
            out.append({'id': f'{directory.name}/{prefix}', 'directory': directory.name, 'prefix': prefix,
                        'ticket': tid, 'title': row['ticket']['title'] if row else None, 'current_attempt': current,
                        'role': role, 'lens': lens, 'agent': agent, 'started': started, 'finished': finished,
                        'seconds': (finished - started) if finished else None, 'status': status,
                        'verdict': verdict, 'summary': summary,
                        'files': {k.strip('.-').replace('-', '_').replace('.txt', '').replace('.json', ''): f.stat().st_size
                                  for k, f in files.items()}})
    out.sort(key=lambda r: (r['started'], r['id']))
    return {'runs': out, 'invocations': _invocations(home), 'not_instrumented': NOT_INSTRUMENTED,
            'timing_source': 'file modification times of each run\'s prompt, log and result'}


def run_log(home, directory, prefix, kind):
    """Tail of one run file. Names are validated against the factory's own naming; nothing else is readable."""
    suffix = {'log': '.log', 'prompt': '-prompt.txt', 'result': '-result.json'}.get(kind)
    if suffix is None or not RUN_DIR.fullmatch(directory or '') or directory in ('.', '..') \
            or not RUN_FILE.fullmatch((prefix or '') + suffix):
        raise ValueError('invalid run file')
    base = (Path(home) / 'logs').resolve()
    path = (base / directory / (prefix + suffix)).resolve()
    if path.parent.parent != base or not path.is_file():
        raise KeyError(directory)
    size = path.stat().st_size
    with path.open('rb') as handle:
        handle.seek(max(0, size - LOG_TAIL))
        text = handle.read().decode('utf-8', errors='replace')
    return {'directory': directory, 'prefix': prefix, 'kind': kind, 'bytes': size, 'truncated': size > LOG_TAIL,
            'modified': path.stat().st_mtime, 'text': text}


def _invocations(home, limit=60):
    """Factory commands from the local usage trace: start/finish pairs, newest first."""
    from runtime import alive
    from datetime import datetime
    path = Path(home) / 'usage.sqlite3'
    if not path.is_file():
        return []
    con = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
    try:
        events = [_decode(r[0]) for r in con.execute('SELECT event FROM usage_events ORDER BY sequence')]
    except sqlite3.Error:
        return []
    finally:
        con.close()
    by_id = {}
    for e in events:
        if not isinstance(e, dict) or 'invocation' not in e:
            continue
        item = by_id.setdefault(e['invocation'], {'invocation': e['invocation'], 'command': e.get('command'),
                                                  'preview': e.get('preview'), 'pid': e.get('pid')})
        at = datetime.fromisoformat(e['at']).timestamp() if e.get('at') else None
        if e.get('event') == 'start':
            item['started'] = at
        elif e.get('event') == 'finish':
            item.update(finished=at, outcome=e.get('outcome'), exit_code=e.get('exit_code'),
                        seconds=(e.get('duration_ms') or 0) / 1000)
    items = sorted(by_id.values(), key=lambda i: i.get('started') or 0, reverse=True)[:limit]
    for item in items:
        if 'outcome' not in item:
            # runtime.alive, never os.kill(pid, 0): on Windows that terminates the probed process.
            pid = item.get('pid')
            running = type(pid) is int and pid > 0 and alive(pid)
            item['outcome'] = 'running' if running else 'no_finish'
    return items
