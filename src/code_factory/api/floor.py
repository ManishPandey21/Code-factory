"""Factory-floor throughput over a time window."""
from __future__ import annotations
from pathlib import Path

from code_factory.records import is_ticket_subject
from code_factory.api.common import NOT_INSTRUMENTED, _journal, _ledger, _rows
from code_factory.api.queue import queue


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
