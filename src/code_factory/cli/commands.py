"""The memory, coordinator, goal, proposal, plan and context subcommands."""
from __future__ import annotations
import json
from pathlib import Path
import sys

from code_factory.runtime import FactoryError, config, git, lock
from code_factory.records import connect, initialize_db, record
from code_factory import HOME


def memory_command(args, repo, home, c):
    """Owner commands for project memory. Changes take memory.lock, not the coordinator lock,
    so the owner can review proposals while a run is in flight."""
    from code_factory import project_memory as pm
    base = git(repo, 'rev-parse', c['base_ref'])
    needs_name = args.op in ('show', 'approve', 'reject', 'retire', 'verify')
    if needs_name and not args.name:
        raise FactoryError(f'memory {args.op} needs --name')
    if args.op == 'add' and not args.file:
        raise FactoryError('memory add needs --file')
    try:
        if args.op == 'list':
            memories = pm.listing(home, args.status)
            redacted = [{'name': m.get('name'),
                         'status': m.get('status'),
                         'type': m.get('type'),
                         'description': m.get('description'),
                         'updated': m.get('updated'),
                         'source': m.get('source')} for m in memories]
            print(json.dumps({'memories': redacted}, indent=2))
            return 0
        if args.op == 'show':
            print(json.dumps(pm.show(repo, home, c, args.name, base), indent=2))
            return 0
        home.mkdir(parents=True, exist_ok=True)
        with lock(home, 'memory.lock'):
            if args.op == 'add':
                result = pm.add(home, args.file, base, reviewer=(args.reviewer or 'owner').strip() or 'owner')
            elif args.op == 'approve':
                result = pm.move(home, args.name, 'proposed', 'active', 'approve', args.reviewer, args.note)
            elif args.op == 'reject':
                result = pm.move(home, args.name, 'proposed', 'rejected', 'reject', args.reviewer, args.note)
            elif args.op == 'retire':
                result = pm.move(home, args.name, 'active', 'retired', 'retire', args.reviewer, args.note)
            elif args.op == 'verify':
                result = pm.verify(home, args.name, base, args.reviewer, args.note)
            else:
                with connect(home) as con:
                    pm.write_index(home, con)
                result = {'index': str(pm.root(home) / 'MEMORY.md')}
    except pm.MemoryRefused as exc:
        raise FactoryError(str(exc)) from exc
    print(json.dumps(result))
    return 0


def coordinator_command(repo, home, c):
    """Write the coordinator session's MCP config (the Agent tool) and system segment; print how to start it."""
    from code_factory import coordinator
    coordinator.validate_settings(c)
    coordinator.worker_spec(c)
    folder = home / 'coordinator'
    folder.mkdir(parents=True, exist_ok=True)
    server = HOME / 'coordinator_mcp.py'
    mcp = {'mcpServers': {'factory_coordinator': {'type': 'stdio', 'command': sys.executable,
                                                  'args': [str(server), '--repo', str(repo)],
                                                  'env': {coordinator.DEPTH_ENV: '0'}}}}
    (folder / 'mcp.json').write_text(json.dumps(mcp, indent=2), encoding='utf-8')
    (folder / 'system-segment.md').write_text(coordinator.coordinator_segment(c), encoding='utf-8')
    print(json.dumps({'mcp_config': str(folder / 'mcp.json'), 'system_segment': str(folder / 'system-segment.md'),
                      'start': f'claude --mcp-config "{folder / "mcp.json"}" --append-system-prompt '
                               f'"$(cat "{folder / "system-segment.md"}")" '
                               '--allowedTools mcp__factory_coordinator__Agent',
                      'note': 'Agent calls can take minutes; set MCP_TOOL_TIMEOUT (ms) above your timeout_seconds.'},
                     indent=2))
    return 0


def goal_command(args, home):
    from code_factory import goals
    sub = args.goal_action
    if sub in ('show', 'close', 'abandon', 'reopen', 'replan') and not args.goal:
        raise FactoryError(f'goal {sub} requires --goal')
    if sub == 'list':
        with connect(home) as con:
            if not goals.table_exists(con):
                print(json.dumps({'goals': []}, indent=2))
                return 0
            print(json.dumps({'goals': [goals.goal_view(r) for r in con.execute('SELECT * FROM goals ORDER BY created, id')]}, indent=2))
        return 0
    if sub == 'show':
        with connect(home) as con:
            print(json.dumps(goals.goal_view(goals.get_goal(con, args.goal)), indent=2))
        return 0
    with lock(home):
        initialize_db(home)
        with connect(home) as con:
            if sub == 'add':
                if not args.file:
                    raise FactoryError('goal add requires --file')
                try:
                    g = json.loads(Path(args.file).read_text(encoding='utf-8'))
                except (OSError, ValueError) as exc:
                    raise FactoryError(f'Cannot read goal file: {exc}') from exc
                result = goals.add_goal(con, goals.validate_goal(g))
            elif sub == 'replan':
                result = goals.replan_goal(con, args.goal, args.reviewer, args.note, args.extra_runs)
            else:
                state = {'close': 'CLOSED', 'abandon': 'ABANDONED', 'reopen': 'OPEN'}[sub]
                result = goals.set_goal_state(con, args.goal, state, args.reviewer, args.note)
    print(json.dumps(result))
    return 0


def proposal_command(args, home, c):
    from code_factory import planner
    sub = args.proposal_action
    if sub == 'list':
        with connect(home) as con:
            print(json.dumps({'proposals': planner.proposal_views(con, args.goal)}, indent=2))
        return 0
    if not (args.id and args.reviewer and args.note):
        raise FactoryError(f'proposal {sub} requires --id, --reviewer and --note')
    with lock(home):
        initialize_db(home)
        with connect(home) as con:
            if sub == 'approve':
                result = planner.approve_proposal(con, c, args.id, args.reviewer, args.note)
            else:
                result = {'id': args.id, 'state': 'REJECTED',
                          'invalidated': planner.reject_proposal(con, args.id, args.reviewer, args.note)}
    print(json.dumps(result))
    return 0


def plan_command(args, repo, home, c):
    from code_factory import planner
    if not args.execute:
        with connect(home) as con:
            reason = planner.eligible(con, args.goal)
        print(json.dumps({'goal': args.goal, 'eligible': reason is None, 'reason': reason}, indent=2))
        return 0
    with lock(home):
        initialize_db(home)
        result = planner.run_planner(repo, home, c, args.goal)
    print(json.dumps({'goal': args.goal, **result}, indent=2))
    return 1 if result['error'] else 0


def context_show(args, home, repo):
    from code_factory import context_window
    try:
        c = config(repo)
    except (FactoryError, OSError, ValueError, KeyError, TypeError):
        c = {}
    with connect(home) as con:
        if con.execute('SELECT 1 FROM tickets WHERE id=?', (args.ticket,)).fetchone() is None:
            raise FactoryError('Unknown ticket: ' + args.ticket)
        if args.expand is not None:
            items = context_window.expand(con, home, args.ticket, args.expand)
            print(json.dumps([context_window.item_dict(i) for i in items], indent=2))
        else:
            threshold = context_window.settings(c, None)['breaker_failures']
            print(json.dumps({'ticket': args.ticket, 'breaker': context_window.breaker_state(con, args.ticket, threshold),
                              'boundaries': context_window.boundaries(con, args.ticket)}, indent=2))
    return 0


def context_command(args, home, repo=None):
    if args.context_action == 'show':
        return context_show(args, home, repo)
    if not (args.reviewer or '').strip():
        raise FactoryError('context reset-breaker requires a nonempty --reviewer')
    with lock(home):
        initialize_db(home)
        with connect(home) as con:
            row = con.execute('SELECT state FROM tickets WHERE id=?', (args.ticket,)).fetchone()
            if row is None:
                raise FactoryError('Unknown ticket: ' + args.ticket)
            record(con, args.ticket, row['state'], {'action': 'context_breaker_reset', 'reviewer': args.reviewer.strip()})
    print(json.dumps({'ticket': args.ticket, 'breaker': 'closed', 'reviewer': args.reviewer.strip()}))
    return 0
