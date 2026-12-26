"""The human-gate queue."""
from __future__ import annotations
import json
from code_factory.api.agents import _memory
from code_factory.api.common import _config, _in_flight_owned, _ledger, _rows
from code_factory.api.tickets import currency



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
    from code_factory.autopilot import inbox, mark_repairs, plan_round, planning_items, policy_notes
    from code_factory.context_window import inbox_items
    from code_factory.runtime import attempt_limit
    c = _config(repo) or {}
    with _ledger(home) as con:
        rows = _rows(con)
        mark_repairs(con, rows)
        planning = planning_items(con, _config(repo))
        context = inbox_items(con, c)
    if repo is not None:
        currency(repo, c, rows)
    memory = _memory(home)
    _, escalations = plan_round(rows, json.loads(json.dumps(memory)), attempt_limit=attempt_limit(c),
                                can_repair=c.get('repair_policy') is not None, publish=False,
                                auto_policy=(c.get('repair_policy') or {}).get('auto'))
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
        from code_factory.autopilot import memory_inbox
        out['memory'] = memory_inbox(repo, home, c)
    return out
