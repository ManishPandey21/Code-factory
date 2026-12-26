"""Goal records: an objective with allowed paths and budgets that groups tickets."""
from __future__ import annotations
import json
import re
import time
from code_factory.records import record, subject, validate_paths
from code_factory.runtime import FactoryError, within

GOAL_STATES = ('OPEN', 'COMPLETE_PROPOSED', 'CLOSED', 'ABANDONED')
ALLOWED_MOVES = {
    ('OPEN', 'COMPLETE_PROPOSED'): 'complete_proposed',
    ('OPEN', 'ABANDONED'): 'abandon',
    ('COMPLETE_PROPOSED', 'CLOSED'): 'close',
    ('COMPLETE_PROPOSED', 'OPEN'): 'reopen',
    ('COMPLETE_PROPOSED', 'ABANDONED'): 'abandon',
}
PERSON_ACTIONS = ('close', 'abandon', 'reopen')
# Each run is paid; the owner raises it per goal (goal.json, or goal replan --extra-runs N).
DEFAULT_PLANNER_RUNS = 8


def _budget(g, key, default):
    value = g.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 50:
        raise FactoryError(f'{key} must be an integer from 1 to 50')
    return value


def validate_goal(g):
    if not isinstance(g, dict) or not isinstance(g.get('id'), str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', g['id']):
        raise FactoryError('Goal id must be 1–64 letters, numbers, underscores or hyphens')
    if not isinstance(g.get('objective'), str) or not g['objective'].strip():
        raise FactoryError('objective must be a nonempty string')
    for key in ('acceptance', 'paths'):
        if not isinstance(g.get(key), list) or not g[key] or any(not isinstance(x, str) or not x.strip() for x in g[key]):
            raise FactoryError(f'{key} must be a nonempty list of nonempty strings')
    g['paths'] = validate_paths(g['paths'])  # also refuses '.', which has no path parts
    g['max_tickets'] = _budget(g, 'max_tickets', 8)
    g['max_planner_runs'] = _budget(g, 'max_planner_runs', DEFAULT_PLANNER_RUNS)
    return g


def goal_paths_cover(goal, paths):
    return all(any(within(p, root) for root in goal['paths']) for p in paths)


def table_exists(con):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='goals'").fetchone() is not None


def get_goal(con, goal_id):
    row = None if not table_exists(con) else con.execute('SELECT * FROM goals WHERE id=?', (goal_id,)).fetchone()
    if row is None:
        raise FactoryError(f'Unknown goal: {goal_id}')
    return row


def require_open_goal_covering(con, goal_id, paths):
    row = get_goal(con, goal_id)
    if row['state'] != 'OPEN':
        raise FactoryError(f'Goal {goal_id} is {row["state"]}; tickets can only be added to an OPEN goal')
    if not goal_paths_cover(json.loads(row['goal_json']), paths):
        raise FactoryError(f'Ticket paths fall outside the paths of goal {goal_id}')


def goal_load(con, goal_id, exclude_proposal=None):
    """What counts against max_tickets: every ticket of the goal, whatever its state (merged and rejected
    ones included), plus its PROPOSED proposals, except `exclude_proposal` (the one being approved)."""
    count = 0
    for row in con.execute('SELECT ticket FROM tickets'):
        try:
            t = json.loads(row['ticket'])
        except ValueError:
            continue
        if isinstance(t, dict) and t.get('goal') == goal_id:
            count += 1
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='proposals'").fetchone():
        count += con.execute("SELECT COUNT(*) FROM proposals WHERE goal_id=? AND state='PROPOSED' AND id IS NOT ?",
                             (goal_id, exclude_proposal)).fetchone()[0]
    return count


def add_goal(con, g):
    if con.execute('SELECT 1 FROM goals WHERE id=?', (g['id'],)).fetchone():
        raise FactoryError(f'Goal already exists: {g["id"]}')
    now = time.time()
    con.execute('INSERT INTO goals(id,goal_json,state,created,updated) VALUES(?,?,?,?,?)',
                (g['id'], json.dumps(g, sort_keys=True), 'OPEN', now, now))
    record(con, subject('goal', g['id']), 'OPEN', {'action': 'add', 'reviewer': None, 'note': None})
    return {'id': g['id'], 'state': 'OPEN'}


def set_goal_state(con, goal_id, state, reviewer=None, note=None):
    row = get_goal(con, goal_id)
    action = ALLOWED_MOVES.get((row['state'], state))
    if action is None:
        raise FactoryError(f'Goal {goal_id} cannot move from {row["state"]} to {state}')
    reviewer = (reviewer or '').strip() or None
    note = (note or '').strip() or None
    if action in PERSON_ACTIONS and not (reviewer and note):
        raise FactoryError(f'{action} requires a nonempty reviewer and note')
    now = time.time()
    con.execute('UPDATE goals SET state=?,updated=? WHERE id=?', (state, now, goal_id))
    record(con, subject('goal', goal_id), state, {'action': action, 'reviewer': reviewer, 'note': note})
    invalidated = []
    if state in ('ABANDONED', 'CLOSED') and con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='proposals'").fetchone():
        # Pending proposals of a goal that no longer plans can never be approved; they stop asking for a decision.
        reason = f'goal {state.lower()}'
        for r in con.execute("SELECT id FROM proposals WHERE goal_id=? AND state='PROPOSED' ORDER BY id", (goal_id,)).fetchall():
            con.execute("UPDATE proposals SET state='INVALID', reason=?, decided=? WHERE id=?", (reason, now, r['id']))
            record(con, subject('proposal', r['id']), 'INVALID', {'action': 'invalidate', 'goal': goal_id, 'reason': reason})
            invalidated.append(r['id'])
    return {'id': goal_id, 'state': state, **({'invalidated': invalidated} if invalidated else {})}


def replan_goal(con, goal_id, reviewer, note, extra_runs=0):
    """Owner's request to plan an OPEN goal again: the note is shown to the planner and the event changes the
    goal digest, as a reopen does. extra_runs raises max_planner_runs; planner_runs is never reset."""
    row = get_goal(con, goal_id)
    if row['state'] != 'OPEN':
        raise FactoryError(f'Goal {goal_id} is {row["state"]}; only an OPEN goal can be replanned')
    reviewer = (reviewer or '').strip() or None
    note = (note or '').strip() or None
    if not (reviewer and note):
        raise FactoryError('replan requires a nonempty reviewer and note')
    if isinstance(extra_runs, bool) or not isinstance(extra_runs, int) or not 0 <= extra_runs <= 50:
        raise FactoryError('extra-runs must be an integer from 0 to 50')
    g = json.loads(row['goal_json'])
    limit = g.get('max_planner_runs', DEFAULT_PLANNER_RUNS) + extra_runs
    if limit > 50:
        raise FactoryError(f'max_planner_runs would be {limit}; it must stay at most 50')
    g['max_planner_runs'] = limit
    con.execute('UPDATE goals SET goal_json=?,updated=? WHERE id=?', (json.dumps(g, sort_keys=True), time.time(), goal_id))
    record(con, subject('goal', goal_id), 'OPEN', {'action': 'replan', 'reviewer': reviewer, 'note': note,
                                                   'extra_runs': extra_runs, 'max_planner_runs': limit})
    return {'id': goal_id, 'state': 'OPEN', 'planner_runs': row['planner_runs'], 'max_planner_runs': limit}


def goal_view(row):
    return {'id': row['id'], 'state': row['state'], 'goal': json.loads(row['goal_json']),
            'planner_runs': row['planner_runs'], 'last_digest': row['last_digest']}
