#!/usr/bin/env python3
"""CLI entry point and guarded draft publication."""
from __future__ import annotations
import argparse
import concurrent.futures
import json
import re
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from code_factory import review_policy
from code_factory import ticket_states
from code_factory.runtime_requirements import require_git_version
from code_factory.ticket_controls import control, require_unheld, change_control
from code_factory.skill_inventory import helper_prompt
from code_factory.egm import validate_handoff
from code_factory.verification_policy import validate_policy

from code_factory.runtime import FactoryError, TransientError, alive, attempt_limit, command, config, config_hash, default_config, git, interrupt, locations, lock, require_committed_config
from code_factory.runtime import diff_paths  # noqa: F401 - tests reach it as factory.diff_paths
from code_factory.records import add_ticket, connect, initialize_db, record, refreshed, update, validate_ticket
from code_factory.dispatch import builder_key, execute_ticket, reviewer_spec_for, select_tickets
# Re-exported: tests and scripts reach these as factory.<name>, and repair.py as f.<name>
# (tests/test_module_surface.py checks the repair.py names).
from code_factory.runtime import assert_committed_scope, overlap, reserved, run_agent  # noqa: F401
from code_factory.dispatch import repair_builder_key, routing_evidence  # noqa: F401
from code_factory.evidence import guard_verification_inputs, sha_file  # noqa: F401
from code_factory.evidence import candidate_currency, refuse_links, verify_candidate
from code_factory.cli.publication import (  # noqa: F401 - moved; reachable as factory.<name>
    publish, policy_approve,
)
from code_factory.cli.reconcile import (  # noqa: F401 - moved; reachable as factory.<name>
    ANCESTRY_LOST, RESTORABLE, merged_from, reconcile_ancestry,
)
from code_factory.cli.refresh import (  # noqa: F401 - moved; reachable as factory.<name>
    REFRESH_REFUSALS, refresh, clean_base,
)
from code_factory.cli.commands import (  # noqa: F401 - moved; reachable as factory.<name>
    memory_command, coordinator_command, goal_command, proposal_command, plan_command, context_show, context_command,
)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='action', required=True)
    for name in ('init', 'add', 'status', 'run', 'recover', 'unlock', 'publish', 'retry', 'reject', 'hold', 'release', 'approve', 'repair', 'events', 'dashboard', 'intake', 'link-issue', 'autopilot', 'inbox', 'policy-approve', 'ledger-verify', 'memory', 'reconcile', 'refresh'):
        p = subs.add_parser(name)
        p.add_argument('--repo', required=True)
        if name == 'init':
            p.add_argument('--apply', action='store_true')
        if name in ('add', 'recover', 'publish', 'retry', 'reject', 'hold', 'release', 'approve', 'repair', 'intake', 'link-issue', 'policy-approve', 'refresh'):
            p.add_argument('--ticket', required=True)
        if name in ('intake', 'link-issue'):
            p.add_argument('--issue', required=True, help='Canonical GitHub Issue URL')
        if name == 'add':
            p.add_argument('--idempotent', action='store_true')
            p.add_argument('--over-limit', action='store_true',
                           help="add past the goal's max_tickets; needs --reviewer and --note, recorded in the ledger")
            p.add_argument('--reviewer')
            p.add_argument('--note')
        if name in ('hold', 'release'):
            p.add_argument('--hold-version', type=int, required=True)
            p.add_argument('--reason', required=True)
        if name in ('run', 'publish', 'repair', 'intake', 'link-issue', 'autopilot', 'policy-approve', 'reconcile'):
            p.add_argument('--execute', action='store_true')
        if name == 'run':
            p.add_argument('--no-auto-repair', action='store_true',
                           help='do not repair routine findings after the run (see repair_policy.auto)')
        if name == 'autopilot':
            p.add_argument('--publish', action='store_true',
                           help='also publish verified READY candidates as draft PRs (never merges)')
            p.add_argument('--max-rounds', type=int, default=12)
            p.add_argument('--max-steps', type=int, default=6,
                           help='maximum run/repair invocations that start agents')
            p.add_argument('--max-minutes', type=float, default=240)
        if name in ('approve', 'repair', 'policy-approve'):
            p.add_argument('--head', required=True)
        if name in ('approve', 'policy-approve'):
            p.add_argument('--risk-digest', required=True)
        if name == 'reject':
            p.add_argument('--expect-head', required=True,
                           help="head SHA of the candidate you reviewed, or 'none' for a ticket without one")
            p.add_argument('--reason', required=True)
        if name == 'approve':
            p.add_argument('--reviewer', required=True)
            p.add_argument('--note', required=True)
        if name == 'repair':
            p.add_argument('--source', choices=('review', 'github'), required=True)
            p.add_argument('--run-id', type=int)
            p.add_argument('--auto', action='store_true',
                           help='narrow repair of routine review findings only (needs repair_policy.auto)')
        if name == 'events':
            p.add_argument('--after', type=int, default=0)
            p.add_argument('--limit', type=int, default=100)
            p.add_argument('--follow', action='store_true')
        if name == 'ledger-verify':
            p.add_argument('--expect', metavar='SEQUENCE:HASH',
                           help='a chain head saved earlier, outside the ledger; fails if it no longer matches')
        if name == 'dashboard':
            p.add_argument('--port', type=int, default=8765)
        if name == 'run':
            p.add_argument('--limit', type=int, default=2)
        if name == 'memory':
            p.add_argument('op', choices=('list', 'show', 'add', 'approve', 'reject', 'retire', 'verify', 'reindex'))
            p.add_argument('--name')
            p.add_argument('--file', type=Path, help='memory markdown file to add (memory add)')
            p.add_argument('--status', choices=('active', 'proposed', 'rejected', 'retired'))
            p.add_argument('--reviewer')
            p.add_argument('--note')
    p = subs.add_parser('goal')
    p.add_argument('goal_action', choices=('add', 'list', 'show', 'close', 'abandon', 'reopen', 'replan'))
    p.add_argument('--repo', required=True)
    p.add_argument('--file')
    p.add_argument('--goal')
    p.add_argument('--reviewer')
    p.add_argument('--note')
    p.add_argument('--extra-runs', type=int, default=0,
                   help='replan only: raise max_planner_runs by this many runs')
    p = subs.add_parser('proposal', help='list planner proposals, or approve or reject one as the owner')
    p.add_argument('proposal_action', choices=('list', 'approve', 'reject'))
    p.add_argument('--repo', required=True)
    p.add_argument('--goal')
    p.add_argument('--id')
    p.add_argument('--reviewer')
    p.add_argument('--note')
    p = subs.add_parser('context', help='show a ticket\'s context boundaries, or reset its circuit breaker')
    p.add_argument('context_action', choices=('reset-breaker', 'show'))
    p.add_argument('--repo', required=True)
    p.add_argument('--ticket', required=True)
    p.add_argument('--reviewer', help='reset-breaker: who resets it')
    p.add_argument('--expand', type=int, help='show: print the items boundary SEQUENCE replaced')
    p = subs.add_parser('fan-out', help='run isolated read-only worker agents in parallel (RunParallel)')
    p.add_argument('--repo', required=True)
    p.add_argument('--tasks', required=True, type=Path,
                   help='JSON list of {id, prompt, mode: research|review, description}')
    p.add_argument('--limit', type=int, help='workers at once (default coordinator.max_workers)')
    p = subs.add_parser('coordinator', help='write the coordinator session\'s Agent tool config and system segment')
    p.add_argument('--repo', required=True)
    p = subs.add_parser('plan', help='preview or run the planner for one goal; proposals wait for a person')
    p.add_argument('--repo', required=True)
    p.add_argument('--goal', required=True)
    p.add_argument('--execute', action='store_true')
    args = parser.parse_args(argv)
    require_git_version()
    repo, home = locations(args.repo)
    from code_factory.usage_trace import traced
    return traced(home, args, lambda: dispatch_command(args, repo, home))


def ticket_rows(con):
    rows = [dict(r) for r in con.execute('SELECT * FROM tickets ORDER BY updated,id')]
    from code_factory.issue_intake import issue_link
    for row in rows:
        row.update(control(con, row['id']))
        row['source_issue'] = issue_link(con, row['id'])
    return rows


def dispatch_command(args, repo, home):
    git(repo, 'rev-parse', '--verify', 'HEAD')
    cfg = repo / '.infra-factory/config.json'
    if args.action == 'init':
        if not args.apply:
            print(json.dumps({'dry_run': True, 'config': str(cfg), 'state_directory': str(home), 'defaults': default_config(repo)}, indent=2))
            return 0
        home.mkdir(parents=True, exist_ok=True)
        with lock(home):
            cfg.parent.mkdir(exist_ok=True)
            if not cfg.exists():
                with cfg.open('x', encoding='utf-8') as f:
                    json.dump(default_config(repo), f, indent=2)
            initialize_db(home)
        print('Initialized; configure nonempty checks and authenticated CLI commands before execution.')
        return 0
    if (not (home / 'ledger.sqlite3').exists() or
            (not cfg.exists() and args.action not in ('status', 'hold', 'release', 'events', 'dashboard', 'ledger-verify',
                                                      'context'))):
        raise FactoryError('Run init --apply first')
    if args.action == 'goal':
        return goal_command(args, home)
    if args.action == 'ledger-verify':
        from code_factory.ledger_chain import parse_anchor, verify_file
        try:
            expect = parse_anchor(args.expect) if args.expect is not None else None
        except ValueError as exc:
            raise FactoryError(str(exc)) from exc
        result = verify_file(home / 'ledger.sqlite3', expect)
        print(json.dumps(result, indent=2))
        return 0 if result['ok'] else 1
    if args.action in ('events', 'dashboard'):
        from code_factory.ledger_view import serve, events
        if args.action == 'dashboard':
            serve(home, args.port, repo=repo)
        else:
            events(home, args.after, args.limit, args.follow, repo=repo)
        return 0
    if args.action in ('hold', 'release'):
        with lock(home), connect(home) as con:
            initialize_db(home)
            state, controls = change_control(con, args.ticket, args.hold_version, args.reason,
                                             release=args.action == 'release')
            record(con, args.ticket, state, {'action': args.action, 'reason': args.reason, **controls})
        print(json.dumps({'id': args.ticket, **controls}))
        return 0
    if args.action == 'context':
        return context_command(args, home, repo)
    config_error = None
    try:
        c = config(repo)
    except (FactoryError, OSError, ValueError, KeyError, TypeError) as exc:
        if args.action != 'status':
            raise
        c, config_error = None, str(exc)
    if args.action == 'status':
        try:
            current_base = git(repo, 'rev-parse', c['base_ref']) if c is not None else None
        except (FactoryError, OSError, KeyError):
            current_base = None
        with connect(home) as con:
            rows = [dict(r) for r in con.execute('SELECT * FROM tickets ORDER BY updated,id')]
            for row in rows:
                row.update(control(con, row['id']))
                from code_factory.issue_intake import issue_link
                row['source_issue'] = issue_link(con, row['id'])
                row['publication_held'] = row['hold_reason'] is not None
        for row in rows:
            row['ticket'] = json.loads(row['ticket'])
            # verification_error says why the evidence is not current (None when it is, or not checked).
            row['verification_current'], row['verification_error'] = False, None
            if row['state'] in ('READY', 'AWAITING_HUMAN') and c is not None:
                row['verification_current'], row['verification_error'] = candidate_currency(repo, c, row)
            if row['review_json']:
                row['review_json'] = json.loads(row['review_json'])
        print(json.dumps({'tickets': rows, 'base': current_base, 'coordinator_locked': (home / 'coordinator.lock').exists(),
                          'configuration_error': config_error}, indent=2))
        return 0
    if args.action == 'proposal':
        return proposal_command(args, home, c)
    if args.action == 'plan':
        return plan_command(args, repo, home, c)
    if args.action in ('autopilot', 'inbox'):
        # The supervisor holds only its own lock: every step it takes is a child
        # factory.py command that acquires the coordinator lock and validates itself.
        from code_factory.autopilot import Autopilot, show_inbox
        if args.action == 'inbox':
            return show_inbox(repo, home, c)
        if args.max_rounds < 1 or args.max_steps < 0 or args.max_minutes <= 0:
            raise FactoryError('autopilot budgets must be positive')
        if args.execute:
            require_committed_config(repo, c)
        with lock(home, 'autopilot.lock'):
            return Autopilot(repo, home, c, execute=args.execute, publish=args.publish,
                             max_rounds=args.max_rounds, max_steps=args.max_steps,
                             max_minutes=args.max_minutes).loop()
    if args.action == 'memory':
        return memory_command(args, repo, home, c)
    if args.action == 'fan-out':
        from code_factory import coordinator
        try:
            tasks = json.loads(args.tasks.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise FactoryError(f'cannot read --tasks: {exc}') from None
        summary = coordinator.run_parallel(repo, home, c, tasks, limit=args.limit)
        print(json.dumps(summary, indent=2))
        return 0 if all(r['ok'] for r in summary['results']) else 1
    if args.action == 'coordinator':
        return coordinator_command(repo, home, c)
    if args.action == 'unlock':
        # A killed controller can leave coordinator.lock behind with no RUNNING ticket
        # (for example during add/retry/publish); recover cannot clear that case.
        with lock(home, 'recovery.lock'):
            target = home / 'coordinator.lock'
            if not target.exists():
                print('No coordinator lock is present.')
                return 0
            try:
                owner = json.loads(target.read_text(encoding='utf-8'))
            except ValueError:
                owner = None
            if (not isinstance(owner, dict) or owner.get('host') != socket.gethostname()
                    or type(owner.get('pid')) is not int or alive(owner['pid'])):
                raise FactoryError('Lock owner is alive or cannot be verified local; refusing to unlock')
            with connect(home) as con:
                stale = [r['id'] for r in con.execute("SELECT id FROM tickets WHERE state IN ('RUNNING','REVIEWING')")]
            if stale:
                raise FactoryError('Tickets still marked in flight: ' + ', '.join(stale) + '; use recover --ticket ID for each')
            target.unlink()
        print('Removed the stale coordinator lock; no ticket or process was altered.')
        return 0
    if args.action == 'recover':
        # A second recovery must not unlink a newly acquired coordinator lock.
        with lock(home, 'recovery.lock'):
            with connect(home) as con:
                row = con.execute('SELECT * FROM tickets WHERE id=?', (args.ticket,)).fetchone()
            if not row or row['state'] not in ('RUNNING', 'REVIEWING'):
                raise FactoryError('Recovery applies only to stale RUNNING/REVIEWING tickets')
            if row['owner_host'] != socket.gethostname() or alive(row['owner_pid']):
                raise FactoryError('Ticket owner is alive or unknown; refusing recovery')
            target = home / 'coordinator.lock'
            if target.exists():
                owner = json.loads(target.read_text(encoding='utf-8'))
                if owner.get('host') != socket.gethostname() or alive(owner.get('pid')):
                    raise FactoryError('Lock owner is alive or cannot be verified local; refusing recovery')
                target.unlink()
            with lock(home), connect(home) as con:
                initialize_db(home)
                ticket_states.check(args.ticket, row['state'], 'BLOCKED')
                con.execute("UPDATE tickets SET state='BLOCKED', error=?, updated=? WHERE id=? AND state IN ('RUNNING','REVIEWING')", ('Recovered stale task; inspect retained worktree and logs manually. No process was killed.', time.time(), args.ticket))
                record(con, args.ticket, 'BLOCKED', {'action': 'recover', 'from': row['state']})
        print('Recovered to BLOCKED; retained files and processes were not altered.')
        return 0
    with lock(home):
        initialize_db(home)
        if args.action in ('intake', 'link-issue'):
            from code_factory.issue_intake import intake
            print(json.dumps(intake(repo, home, c, args)))
            return 0
        if args.action == 'approve':
            require_committed_config(repo, c)
            with connect(home) as con:
                require_unheld(con, args.ticket)
                row = con.execute('SELECT * FROM tickets WHERE id=?', (args.ticket,)).fetchone()
            if not row or row['state'] != 'AWAITING_HUMAN' or row['head_sha'] != args.head:
                raise FactoryError('Approval requires the exact AWAITING_HUMAN candidate')
            review = verify_candidate(repo, c, row, require_approval=False)
            if review.get('risk', {}).get('digest') != args.risk_digest:
                raise FactoryError('Risk digest changed')
            if not args.reviewer.strip() or not args.note.strip():
                raise FactoryError('Human reviewer and approval note must be nonempty')
            review['human_approval'] = {'head': args.head, 'risk_digest': args.risk_digest,
                'policy': config_hash(c), 'reviewer': args.reviewer.strip(), 'note': args.note.strip(), 'at': time.time()}
            update(home, args.ticket, 'READY', review_json=json.dumps(review), error=None)
            print(json.dumps({'id': args.ticket, 'head': args.head, 'state': 'READY'}))
            return 0
        if args.action == 'policy-approve':
            return policy_approve(repo, home, c, args)
        if args.action == 'repair':
            from code_factory.repair import repair_candidate
            if args.execute:
                require_committed_config(repo, c)
            return repair_candidate(sys.modules[__name__], repo, home, c, args, auto=args.auto)
        if args.action == 'reject':
            reason = args.reason.strip()
            if not reason:
                raise FactoryError('Reject needs a nonempty --reason')
            expected = None if args.expect_head == 'none' else args.expect_head.lower()
            if expected is not None and not re.fullmatch('[0-9a-f]{40}', expected):
                raise FactoryError('pass the full 40-character head (status shows it, or none)')

            def reviewed(con):
                head = con.execute('SELECT head_sha FROM tickets WHERE id=?', (args.ticket,)).fetchone()
                if head is None or head['head_sha'] != expected:
                    raise FactoryError('The candidate changed since you reviewed it; review the current candidate again '
                                       '(status shows its head) and reject with its --expect-head')

            with connect(home) as con:
                require_unheld(con, args.ticket)
                row = con.execute('SELECT * FROM tickets WHERE id=?', (args.ticket,)).fetchone()
            if not row or row['state'] not in ('PENDING', 'BLOCKED', 'READY', 'AWAITING_HUMAN'):
                raise FactoryError('Reject applies only to inactive unmerged tickets')
            with connect(home) as con:
                reviewed(con)
            if row['head_sha']:
                merged = subprocess.run(['git', '-C', str(repo), 'merge-base', '--is-ancestor', row['head_sha'], c['base_ref']], timeout=60).returncode
                if merged != 1:
                    raise FactoryError('Candidate merged or ancestry unavailable; explicit revert ticket required')
            update(home, args.ticket, 'REJECTED', error='Rejected: ' + reason, guard=reviewed,
                   details={'action': 'reject', 'reason': reason, 'head': expected})
            print('Rejected without modifying base or deleting work. This is not a production rollback.')
            return 0
        if args.action == 'retry':
            with connect(home) as con:
                require_unheld(con, args.ticket)
                row = con.execute('SELECT * FROM tickets WHERE id=?', (args.ticket,)).fetchone()
                if not row or row['state'] != 'BLOCKED':
                    raise FactoryError('Only BLOCKED tickets may be explicitly retried')
                if row['attempts'] >= attempt_limit(c):
                    raise FactoryError('Maximum attempt budget reached; a replacement inherits this history')
                ticket_states.check(args.ticket, row['state'], 'PENDING')
                con.execute("UPDATE tickets SET state='PENDING',updated=? WHERE id=?", (time.time(), args.ticket))
                record(con, args.ticket, 'PENDING', {'action': 'retry', 'attempts_used': row['attempts']})
            print(json.dumps({'id': args.ticket, 'state': 'PENDING', 'attempts_used': row['attempts'], 'maximum_attempts': attempt_limit(c)}))
            return 0
        if args.action == 'refresh':
            return refresh(repo, home, c, args.ticket)
        if args.action == 'publish':
            with connect(home) as con:
                require_unheld(con, args.ticket)
            if args.execute:
                # A refusal of the configuration says nothing about the candidate, so it must
                # not reach the handler below that demotes a READY ticket.
                require_committed_config(repo, c)
            try:
                return publish(repo, home, c, args.ticket, args.execute)
            except TransientError:
                raise
            except Exception as exc:
                if args.execute:
                    with connect(home) as con:
                        row = con.execute('SELECT state FROM tickets WHERE id=?', (args.ticket,)).fetchone()
                    if row and row['state'] == 'READY':
                        update(home, args.ticket, 'BLOCKED', error='Publication eligibility revoked: ' + str(exc))
                raise
        if args.action == 'add':
            t = validate_ticket(json.loads(Path(args.ticket).read_text(encoding='utf-8')))
            validate_handoff(repo, t, required=c.get('workflow') == 'egm')
            override = None
            if args.over_limit:
                if t.get('goal') is None:
                    raise FactoryError('--over-limit applies only to goal tickets')
                if not (args.reviewer or '').strip() or not (args.note or '').strip():
                    raise FactoryError('--over-limit needs a nonempty --reviewer and --note')
                override = {'reviewer': args.reviewer.strip(), 'note': args.note.strip()}
            elif args.reviewer or args.note:
                raise FactoryError('--reviewer and --note on add are only for --over-limit')
            with connect(home) as con:
                reply = add_ticket(con, c, t, idempotent=args.idempotent, override=override)
            print(json.dumps(reply))
            return 0
        if args.action == 'reconcile':
            base = clean_base(repo, c, args.execute)
            with connect(home) as con:
                changes = reconcile_ancestry(con, repo, base, ticket_rows(con), args.execute)
            print(json.dumps({'dry_run': not args.execute, 'base': base, 'changes': changes}))
            return 0
        if not 1 <= args.limit <= 2:
            raise FactoryError('limit must be 1 or 2')
        base = clean_base(repo, c, args.execute)
        with connect(home) as con:
            # Manual merges are recognized only by exact candidate ancestry.
            rows = ticket_rows(con)
            reconcile_ancestry(con, repo, base, rows, args.execute)
        if any(r['state'] in ('RUNNING', 'REVIEWING') for r in rows):
            raise FactoryError('Stale running tasks require explicit recover before another run')
        # Fail before any agent is paid for, not after the builder has finished.
        refuse_links(repo, base)
        waiting = {}
        selected = select_tickets(rows, min(args.limit, c['max_parallel']), waiting)
        print(json.dumps({'dry_run': not args.execute, 'base': base, 'selected': [t['id'] for t in selected], 'waiting': waiting}), flush=True)
        if not args.execute:
            return 0
        if not isinstance(c.get('checks'), list) or not c['checks']:
            raise FactoryError('Configure at least one check argv; missing checks are never green')
        with connect(home) as con:
            free = {t['id'] for t in selected if refreshed(con, t['id'])}
        for ticket in selected:
            attempts = next(r['attempts'] for r in rows if r['id'] == ticket['id'])
            if attempts >= attempt_limit(c) and ticket['id'] not in free:
                raise FactoryError('Maximum attempt budget reached for ' + ticket['id'])
            validate_handoff(repo, ticket, required=c.get('workflow') == 'egm')
            validate_policy(c, ticket)
        for check in c['checks']:
            command({'argv': check}, {})
        for role in review_policy.required_commands(c.get('review_policy', {})):
            command(c['commands'][role], {})
        for t in selected:
            for lens in ('standards', 'spec'):
                command(reviewer_spec_for(c, t, lens), {})
        for role in {builder_key(c, t) for t in selected}:
            command(c['commands'][role], {})
            helper_prompt(c['commands'][role])
            if role != 'reviewer':
                skill = Path(c['commands'][role].get('primary_skill', ''))
                if not skill.is_absolute() or not skill.is_file():
                    raise FactoryError(f'Configure an existing absolute primary_skill path for {role}')
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(execute_ticket, repo, home, c, t, base) for t in selected]
            for future in futures:
                future.result()
        if not args.no_auto_repair:
            from code_factory.repair import auto_repairs
            auto_repairs(sys.modules[__name__], repo, home, c, [t['id'] for t in selected])
        with connect(home) as con:
            outcomes = {t['id']: con.execute('SELECT state FROM tickets WHERE id=?', (t['id'],)).fetchone()['state'] for t in selected}
        print(json.dumps({'outcomes': outcomes}, indent=2))
        return 1 if any(s not in ('READY', 'AWAITING_HUMAN') for s in outcomes.values()) else 0


if __name__ == '__main__':
    # SIGBREAK is how the autopilot asks a Windows child to stop at the run deadline.
    for _signal in (signal.SIGINT, signal.SIGTERM, getattr(signal, 'SIGBREAK', None)):
        if _signal is not None:
            signal.signal(_signal, interrupt)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print('factory: interrupted; owned child processes were killed and the lock released. '
              'Tickets that were in flight are BLOCKED and count as an attempt.', file=sys.stderr)
        sys.exit(130)
    except (FactoryError, OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.SubprocessError) as exc:
        print(f'factory: {exc}', file=sys.stderr)
        sys.exit(2)
