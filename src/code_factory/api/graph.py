"""The dependency graph of tickets."""
from __future__ import annotations
import json
from code_factory.api.common import NOT_INSTRUMENTED, _config, _ledger, _review_lenses, _reviewer_key, _rows, _table
from code_factory.api.goals import _goal_proposals
from code_factory.api.queue import queue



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
        from code_factory.dispatch import builder_key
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
            holder = {'kind': 'autopilot', 'key': 'autopilot', 'reason': 'retry or automatic repair' if state == 'BLOCKED' else 'publish'}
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
