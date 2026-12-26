"""Goals, their tickets and proposals."""
from __future__ import annotations
import json
from code_factory.api.common import _ledger, _records, _table
from code_factory.api.tickets import _derived, _ticket_errors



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
