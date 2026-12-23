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
import review_policy
import ticket_states
from runtime_requirements import require_git_version
from ticket_controls import control, require_unheld, change_control
from skill_inventory import helper_prompt
from egm import validate_handoff
from verification_policy import validate_policy

from runtime import UNRECORDED_MERGE, FactoryError, TransientError, alive, attempt_limit, command, config, config_hash, default_config, diff_paths, dirty, git, interrupt, invoke, locations, lock, protected, require_clean_base, require_committed_config, within
from records import add_ticket, connect, initialize_db, record, refreshed, update, validate_ticket
from dispatch import builder_key, execute_ticket, reviewer_spec_for, select_tickets
from knowledge import assets_merged, set_asset_status
# Re-exported: tests and scripts reach these as factory.<name>, and repair.py as f.<name>
# (tests/test_module_surface.py checks the repair.py names).
from runtime import assert_committed_scope, overlap, reserved, run_agent  # noqa: F401
from dispatch import repair_builder_key, routing_evidence  # noqa: F401
from evidence import guard_verification_inputs, sha_file  # noqa: F401
from evidence import candidate_currency, refuse_links, verify_candidate


def publish(repo, home, c, ticket_id, execute):
    with connect(home) as con:
        require_unheld(con, ticket_id)
        row = con.execute('SELECT * FROM tickets WHERE id=?', (ticket_id,)).fetchone()
        from issue_intake import issue_link
        source_issue = issue_link(con, ticket_id)
    if source_issue:
        from issue_intake import origin_repository
        if origin_repository(repo) != source_issue['repository']:
            raise FactoryError('Linked issue repository no longer matches origin')
    if not row or row['state'] != 'READY':
        raise FactoryError('Only READY tickets may be published')
    verify_candidate(repo, c, row)  # refuses a stale candidate
    checks = json.loads(row['checks_json'])
    head, base, branch = row['head_sha'], row['base_sha'], row['branch']
    work = Path(row['worktree'])
    from ledger_chain import anchor_text, publication_anchor
    try:
        anchor = publication_anchor(home / 'ledger.sqlite3')
    except ValueError as exc:
        raise FactoryError(str(exc)) from exc
    print(json.dumps({'dry_run': not execute, 'ticket': ticket_id, 'head': head, 'base': base, 'branch': branch, 'draft': True,
                      'source_issue': source_issue['url'] if source_issue else None,
                      'ledger_anchor': f"{anchor['sequence']}:{anchor['hash']}" if anchor['hash'] else None}), flush=True)
    if not execute:
        return 0
    logs = home / 'logs' / ('publish-' + ticket_id + '-' + str(time.time_ns()))
    logs.mkdir(parents=True)
    pushed = False
    try:
        def remote(args, output):
            # stdout is parsed, so stderr (SSH host-key warnings, gh update notices) is kept apart.
            try:
                invoke(args, repo, output, c['timeout_seconds'], split_stderr=True)
            except (FactoryError, OSError, subprocess.SubprocessError) as exc:
                raise TransientError(f'{args[0]} {args[1]} failed: {exc}') from exc
        def verify_remote_base(label):
            output = logs / ('remote-base-' + label + '.txt')
            remote_ref = c['base_ref'] if c['base_ref'].startswith('refs/heads/') else 'refs/heads/' + c['base_ref']
            remote(['git', 'ls-remote', '--exit-code', 'origin', remote_ref], output)
            lines = output.read_text(encoding='utf-8').splitlines()
            expected = base + '\t' + remote_ref
            if lines != [expected]:
                raise FactoryError('Origin base differs from reviewed base; fresh checks/review required')
        verify_remote_base('before')
        # Revalidate all risk, approval, review and test artifacts after remote access.
        verify_candidate(repo, c, row)
        if dirty(work) or git(work, 'rev-parse', 'HEAD') != head or git(repo, 'rev-parse', c['base_ref']) != base:
            raise FactoryError('Snapshot changed during publication checks')
        remote(['git', 'push', 'origin', head + ':refs/heads/' + branch], logs / 'push.log')
        pushed = True
        verify_remote_base('after-push')
        gh_repository = ['--repo', 'github.com/' + source_issue['repository']] if source_issue else []
        def lookup_pr(filename):
            output = logs / filename
            remote(['gh', 'pr', 'list', '--state', 'open', '--head', branch, '--base', c['base_ref'],
                    '--json', 'url,isDraft,headRefOid', *gh_repository], output)
            results = json.loads(output.read_text(encoding='utf-8'))
            if source_issue and (not isinstance(results, list) or any(
                    not isinstance(pr, dict) or not isinstance(pr.get('url'), str) or
                    not re.fullmatch(r'https://github\.com/' + re.escape(source_issue['repository']) +
                                     r'/pull/[1-9][0-9]*', pr['url'], re.I) for pr in results)):
                raise FactoryError('Draft PR repository differs from linked issue/origin')
            return results
        prs = lookup_pr('pr-lookup.json')
        if prs:
            if len(prs) != 1 or not prs[0]['isDraft'] or prs[0]['headRefOid'] != head:
                raise FactoryError('Existing PR is not a unique draft at the reviewed commit')
            url = prs[0]['url']
        else:
            t = json.loads(row['ticket'])
            body = logs / 'pr-body.md'
            body.write_text(f"Ticket: {ticket_id}\n\nCandidate: {head}\nBase: {base}\n\n"
                            'LOCAL verification only: independently executed policy-selected tests and every policy-selected cold review passed on this exact commit.\n\n'
                            'Evidence digests: ' + ', '.join(checks['cold'].values()) + '\n\n'
                            'This draft requires human review and merge. No automatic merge is enabled.\n\n' +
                            anchor_text(anchor) +
                            ('\nRefs ' + source_issue['url'] + '\n' if source_issue else ''), encoding='utf-8')
            remote(['gh', 'pr', 'create', '--draft', '--base', c['base_ref'], '--head', branch,
                    '--title', (ticket_id + ': ' + t['title']).replace('\n', ' ')[:200], '--body-file', str(body), *gh_repository],
                   logs / 'pr-create.log')
            prs = lookup_pr('pr-verify.json')
            if len(prs) != 1 or not prs[0]['isDraft'] or prs[0]['headRefOid'] != head:
                raise FactoryError('Draft creation result could not be verified')
            url = prs[0]['url']
        verify_remote_base('after-pr')
        if dirty(work) or git(work, 'rev-parse', 'HEAD') != head or git(repo, 'rev-parse', c['base_ref']) != base:
            raise FactoryError('Local snapshot changed during publication; remote draft may exist')
        verify_candidate(repo, c, row)
        update(home, ticket_id, 'READY', pr_url=url, error=None)
        print(json.dumps({'draft_pr': url, 'head': head}))
        return 0
    except TransientError as exc:
        # A network/auth/CLI failure says nothing about the candidate. Keep READY so the
        # owner can fix the transport and rerun publish, which re-validates everything.
        message = ('Publication incomplete: branch was pushed but the draft PR is unconfirmed; rerun publish. ' if pushed
                   else 'Publication did not start. ') + str(exc) + ' Local verification retained.'
        update(home, ticket_id, 'READY', error=message)
        raise TransientError(message)
    except Exception as exc:
        message = ('Publication partial: branch was pushed; inspect remote/PR before retry. ' if pushed else 'Publication failed before confirmed push. ') + str(exc)
        update(home, ticket_id, 'BLOCKED', error=message)
        raise FactoryError(message)


def policy_approve(repo, home, c, args):
    """Sign off a risk gate under the committed approval_policy. Caller holds the lock."""
    import approval_policy
    if args.execute:
        require_committed_config(repo, c)
    with connect(home) as con:
        require_unheld(con, args.ticket)
        row = con.execute('SELECT * FROM tickets WHERE id=?', (args.ticket,)).fetchone()
        table = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='repair_requests'").fetchone()
        repaired = bool(table and con.execute('SELECT 1 FROM repair_requests WHERE ticket_id=?', (args.ticket,)).fetchone())
    if not row or row['state'] != 'AWAITING_HUMAN' or row['head_sha'] != args.head:
        raise FactoryError('Policy approval requires the exact AWAITING_HUMAN candidate')
    review = verify_candidate(repo, c, row, require_approval=False)
    risk = review.get('risk') or {}
    if risk.get('digest') != args.risk_digest:
        raise FactoryError('Risk digest changed')
    policy = c.get('approval_policy')
    files = diff_paths(Path(row['worktree']), row['base_sha'], row['head_sha'])
    def guarded(path):
        return protected(path) or any(within(path, x) for x in c.get('protected_paths', []))
    reasons = approval_policy.decide(policy, risk, files, json.loads(row['ticket']), repaired,
                                     guarded, review_policy.matches)
    decision = {'dry_run': not args.execute, 'ticket': args.ticket, 'head': args.head,
                'risk_level': risk.get('level'), 'approve': not reasons, 'declined_because': reasons}
    print(json.dumps(decision), flush=True)
    if reasons:
        raise FactoryError('Standing approval policy declined: ' + '; '.join(reasons))
    if not args.execute:
        return 0
    review['human_approval'] = {
        'head': args.head, 'risk_digest': args.risk_digest, 'policy': config_hash(c), 'decided_by': 'policy',
        'reviewer': 'standing policy authored by ' + policy['author'].strip(),
        'note': f"Risk {risk['level']} within policy maximum {policy['max_level']}. Policy intent: {policy['note'].strip()}",
        'at': time.time()}
    update(home, args.ticket, 'READY', review_json=json.dumps(review), error=None)
    print(json.dumps({'id': args.ticket, 'head': args.head, 'state': 'READY', 'decided_by': 'policy'}))
    return 0


def memory_command(args, repo, home, c):
    """Owner commands for project memory. Changes take memory.lock, not the coordinator lock,
    so the owner can review proposals while a run is in flight."""
    import project_memory as pm
    base = git(repo, 'rev-parse', c['base_ref'])
    needs_name = args.op in ('show', 'approve', 'reject', 'retire', 'verify')
    if needs_name and not args.name:
        raise FactoryError(f'memory {args.op} needs --name')
    if args.op == 'add' and not args.file:
        raise FactoryError('memory add needs --file')
    try:
        if args.op == 'list':
            print(json.dumps({'memories': pm.listing(home, args.status)}, indent=2))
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
    from usage_trace import traced
    return traced(home, args, lambda: dispatch_command(args, repo, home))


def coordinator_command(repo, home, c):
    """Write the coordinator session's MCP config (the Agent tool) and system segment; print how to start it."""
    import coordinator
    coordinator.validate_settings(c)
    coordinator.worker_spec(c)
    folder = home / 'coordinator'
    folder.mkdir(parents=True, exist_ok=True)
    server = Path(__file__).resolve().with_name('coordinator_mcp.py')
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
    import goals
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
    import planner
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
    import planner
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
    import context_window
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


ANCESTRY_LOST = 'Merge ancestry lost; reconcile before retry'
RESTORABLE = ('BLOCKED', 'AWAITING_HUMAN', 'READY')


def merged_from(con, ticket_id):
    """The state a ticket had when ancestry last recorded it MERGED; None for a legacy event without it."""
    for e in con.execute("SELECT details FROM events WHERE ticket_id=? AND state='MERGED' ORDER BY sequence DESC",
                         (ticket_id,)):
        details = json.loads(e['details'])
        if isinstance(details, dict) and details.get('action') == 'ancestry':
            previous = details.get('previous')
            return previous if previous in RESTORABLE else None
    return None


def reconcile_ancestry(con, repo: Path, base: str, rows: list, execute: bool) -> list[dict]:
    """Recognize manual merges by exact candidate ancestry, and undo them when the base loses the head.

    `rows` are updated in place. Each change is {'ticket', 'from', 'to', 'previous'}: on a merge `previous` is
    the state being left; on lost ancestry it is the state recorded at the merge (None for a legacy ledger,
    which restores BLOCKED rather than guess). Writes to the ledger only when `execute`."""
    changes = []
    for row in rows:
        # A merged head is merged even if review had already blocked it.
        # Do not rewrite an unmerged BLOCKED ticket back to READY.
        if row['state'] not in ('READY', 'AWAITING_HUMAN', 'BLOCKED', 'MERGED') or not row['head_sha']:
            continue
        p = subprocess.run(['git', '-C', str(repo), 'merge-base', '--is-ancestor', row['head_sha'], base], capture_output=True)
        if p.returncode not in (0, 1):
            raise FactoryError('Cannot verify dependency ancestry')
        if p.returncode == 0 and row['state'] != 'MERGED':
            previous, row['state'] = row['state'], 'MERGED'
            changes.append({'ticket': row['id'], 'from': previous, 'to': 'MERGED', 'previous': previous})
            if execute:
                ticket_states.check(row['id'], previous, 'MERGED')
                con.execute('UPDATE tickets SET state=?,updated=? WHERE id=?', ('MERGED', time.time(), row['id']))
                record(con, row['id'], 'MERGED', {'action': 'ancestry', 'base': base, 'previous': previous})
                assets_merged(con, repo, row)
        elif p.returncode == 1 and row['state'] == 'MERGED':
            previous = merged_from(con, row['id'])
            restored = previous or 'BLOCKED'
            row['state'] = restored
            changes.append({'ticket': row['id'], 'from': 'MERGED', 'to': restored, 'previous': previous})
            if not execute:
                continue
            ticket_states.check(row['id'], 'MERGED', restored)
            details = {'action': 'ancestry', 'base': base, 'from': 'MERGED'}
            if previous is None:
                # Review, checks and head stay as they were; only the error says why it stopped.
                row['error'] = details['error'] = ANCESTRY_LOST
                con.execute('UPDATE tickets SET state=?,error=?,updated=? WHERE id=?',
                            (restored, ANCESTRY_LOST, time.time(), row['id']))
            else:
                con.execute('UPDATE tickets SET state=?,updated=? WHERE id=?', (restored, time.time(), row['id']))
            record(con, row['id'], restored, details)
            # Like any move to BLOCKED, the head's rows stay candidates: only a new attempt or a reject
            # withdraws them, and a later merge of the same head promotes them again.
            set_asset_status(con, row['id'], 'candidate', head_sha=row['head_sha'])
    return changes


REFRESH_REFUSALS = {
    'PENDING': 'it has no candidate yet; run builds it',
    'RUNNING': 'it is in flight; wait for it, or recover it if its process is gone',
    'REVIEWING': 'it is in flight; wait for it, or recover it if its process is gone',
    'BLOCKED': 'use retry once you have diagnosed the error',
    'MERGED': 'its candidate is already merged into the base',
    'REJECTED': 'add a superseding ticket instead',
}


def refresh(repo, home, c, ticket_id):
    """Move a stale, unmerged READY/AWAITING_HUMAN candidate without a draft PR back to PENDING (finding 03, D2).

    The caller holds the coordinator lock. The rebuild spends no attempt only when the base moved
    (records.refreshed); otherwise it spends one and is refused at the limit. Refused while the configuration
    is not committed, so a config refusal is never mistaken for stale evidence."""
    base = clean_base(repo, c, True)
    with connect(home) as con:
        require_unheld(con, ticket_id)
        row = con.execute('SELECT * FROM tickets WHERE id=?', (ticket_id,)).fetchone()
    if row is None:
        raise FactoryError('Unknown ticket: ' + ticket_id)
    state, head = row['state'], row['head_sha']
    if state not in ('READY', 'AWAITING_HUMAN'):
        raise FactoryError(f'Refresh applies only to READY or AWAITING_HUMAN candidates; {ticket_id} is {state}: '
                           + REFRESH_REFUSALS.get(state, 'nothing to refresh'))
    if row['pr_url']:
        # A rebuilt head belongs to no open PR, and a merge of the old draft could then never be recorded.
        # Closing the PR does not clear pr_url, so name the two ways out that work.
        raise FactoryError(f'{ticket_id} has a draft PR ({row["pr_url"]}); refresh would orphan it. If you merge it, '
                           f'reconcile --execute records the merge; otherwise close it, then '
                           f'reject --ticket {ticket_id} --expect-head {head or "none"} --reason TEXT and add a superseding ticket')
    if head:
        merged = subprocess.run(['git', '-C', str(repo), 'merge-base', '--is-ancestor', head, base],
                                capture_output=True, timeout=60).returncode
        if merged == 0:
            raise FactoryError(UNRECORDED_MERGE + '; run factory.py reconcile --execute to record it')
        if merged != 1:
            raise FactoryError('Cannot verify candidate ancestry')
    current, reason = candidate_currency(repo, c, dict(row))
    if current:
        raise FactoryError('Candidate evidence is still current on base ' + base + '; publish or approve it '
                           'instead of rebuilding (status shows verification_current)')

    def unchanged(con):
        now = con.execute('SELECT state, head_sha FROM tickets WHERE id=?', (ticket_id,)).fetchone()
        if now is None or (now['state'], now['head_sha']) != (state, head):
            raise FactoryError('The ticket changed while refreshing; check status and try again')

    # Only a moved base makes the rebuild free; any other cause (a touched worktree, edited evidence)
    # spends an attempt like a retry, so refreshing cannot bypass the attempt budget. At the limit it is
    # refused here, as retry is: a PENDING ticket at the limit would make every later run --execute refuse.
    free = row['base_sha'] != base
    if not free and row['attempts'] >= attempt_limit(c):
        raise FactoryError('Maximum attempt budget reached; a replacement inherits this history. Reject it '
                           f'(reject --ticket {ticket_id} --expect-head {head or "none"} --reason "..."), '
                           'then add a superseding ticket')
    # As a new attempt starts: the stale candidate's head, review, checks and handoff no longer describe it.
    # Branch, worktree and evidence files stay on disk; the event keeps the head that was dropped.
    update(home, ticket_id, 'PENDING', guard=unchanged, head_sha=None, review_json=None, checks_json=None,
           handoff_json=None, error=None,
           details={'action': 'refresh', 'reason': reason, 'from': state, 'head': head, 'base': base,
                    'free': free})
    note = ('the base moved since this candidate was built, so its rebuild spends no attempt' if free else
            'the base has not moved, so the rebuild spends an attempt like a retry')
    print(json.dumps({'id': ticket_id, 'state': 'PENDING', 'reason': reason, 'free': free, 'note': note,
                      'attempts_used': row['attempts'], 'maximum_attempts': attempt_limit(c)}))
    return 0


def ticket_rows(con):
    rows = [dict(r) for r in con.execute('SELECT * FROM tickets ORDER BY updated,id')]
    from issue_intake import issue_link
    for row in rows:
        row.update(control(con, row['id']))
        row['source_issue'] = issue_link(con, row['id'])
    return rows


def clean_base(repo, c, execute):
    base = require_clean_base(repo, c)
    if execute:
        require_committed_config(repo, c, base)
    return base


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
        from ledger_chain import parse_anchor, verify_file
        try:
            expect = parse_anchor(args.expect) if args.expect is not None else None
        except ValueError as exc:
            raise FactoryError(str(exc)) from exc
        result = verify_file(home / 'ledger.sqlite3', expect)
        print(json.dumps(result, indent=2))
        return 0 if result['ok'] else 1
    if args.action in ('events', 'dashboard'):
        from ledger_view import serve, events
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
                from issue_intake import issue_link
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
        from autopilot import Autopilot, show_inbox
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
        import coordinator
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
            from issue_intake import intake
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
            from repair import repair_candidate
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
            from repair import auto_repairs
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
