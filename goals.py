"""Goal records: an objective with allowed paths and budgets that groups tickets."""
from __future__ import annotations
import json
import re
import time
from records import record, subject, validate_paths
from runtime import FactoryError, within

GOAL_STATES = ('OPEN', 'COMPLETE_PROPOSED', 'CLOSED', 'ABANDONED')
ALLOWED_MOVES = {
    ('OPEN', 'COMPLETE_PROPOSED'): 'complete_proposed',
    ('OPEN', 'ABANDONED'): 'abandon',
    ('COMPLETE_PROPOSED', 'CLOSED'): 'close',
    ('COMPLETE_PROPOSED', 'OPEN'): 'reopen',
    ('COMPLETE_PROPOSED', 'ABANDONED'): 'abandon',
}
PERSON_ACTIONS = ('close', 'abandon', 'reopen')
# About two planner runs per ticket of the default max_tickets (8): one when it is proposed, one when it settles.
DEFAULT_PLANNER_RUNS = 16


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
    con.execute('UPDATE goals SET state=?,updated=? WHERE id=?', (state, time.time(), goal_id))
    record(con, subject('goal', goal_id), state, {'action': action, 'reviewer': reviewer, 'note': note})
    return {'id': goal_id, 'state': state}


def goal_view(row):
    return {'id': row['id'], 'state': row['state'], 'goal': json.loads(row['goal_json']),
            'planner_runs': row['planner_runs'], 'last_digest': row['last_digest']}
