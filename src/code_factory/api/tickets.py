"""Ticket detail: the commands a person may run, evidence currency and derived records."""
from __future__ import annotations
import json
from pathlib import Path
import re
from code_factory.api.common import DIFF_LIMIT, NOT_INSTRUMENTED, SHA, _config, _git, _journal, _ledger, _records, _rows, _table, _tail



def commands(row, repo):
    """Exact CLI commands a person may run for this ticket ({reviewer}/{note}/{reason} are filled by the UI)."""
    base = ['python', 'factory.py']
    target = ['--repo', str(repo), '--ticket', row['id']]
    from code_factory.autopilot import setup_blocked, stale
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
    from code_factory.evidence import candidate_currency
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


def ticket_detail(home, repo, ticket_id):
    with _ledger(home) as con:
        found = [r for r in _rows(con) if r['id'] == ticket_id]
        if not found:
            raise KeyError(ticket_id)
        row = found[0]
        events = [{'sequence': e['sequence'], 'state': e['state'], 'at': e['at'], 'details': json.loads(e['details'])}
                  for e in con.execute('SELECT * FROM events WHERE ticket_id=? ORDER BY sequence DESC LIMIT 60', (ticket_id,))]
        from code_factory.context_window import boundaries, breaker_state, settings as context_settings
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
