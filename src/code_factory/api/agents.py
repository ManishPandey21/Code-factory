"""The agent roster and the project-memory summary."""
from __future__ import annotations
import json
from pathlib import Path
from code_factory.api.common import NOT_INSTRUMENTED, _config, _journal, _kind, _ledger, _review_lenses, _reviewer_key, _route, _rows, _table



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
    from code_factory.dispatch import builder_key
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


def memory(home):
    """Project memories in every status, with integrity problems (read-only)."""
    from code_factory import project_memory
    if not project_memory.root(home).is_dir():
        return {'memories': []}
    return {'memories': project_memory.listing(home)}
