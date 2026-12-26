"""The audit log: ledger events, their descriptions and chain integrity."""
from __future__ import annotations
import json

from code_factory.records import is_ticket_subject
from code_factory.api.common import _decode, _ledger, _short


HUMAN_ACTIONS = ('hold', 'release')


BIG_FIELDS = ('review_json', 'checks_json')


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
    from code_factory.ledger_chain import verify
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
