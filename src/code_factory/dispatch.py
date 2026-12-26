"""Ticket selection, worker routing and execution orchestration."""
from __future__ import annotations
import concurrent.futures
import contextlib
import json
import os
from pathlib import Path
import socket
import time
from code_factory.instructions import builder_items, reviewer_prompt, risk_prompt
from code_factory.context_window import assemble, compactor_for, settings

from code_factory import review_policy
from code_factory import project_memory
from code_factory import skill_catalog
from code_factory.egm import validate_handoff
from code_factory.verification_policy import validate_policy, validate_spec
from code_factory.cold_workspace import clone_candidate
from code_factory.handoff import read_handoff
from code_factory.knowledge import record_assets

from code_factory.runtime import FactoryError, PromptTooLong, GIT_LOCK, lock, VERIFY_LOCK, assert_committed_scope, attempt_limit, config, config_hash, diff_paths, dirty, git, overlap, reserved, run_agent, scoped, worktree_root
from code_factory.records import connect, record, refreshed, update
from code_factory.evidence import check_evidence_files, cold_checks, guard_verification_inputs, routing_evidence, sha_file, strict_routing, toolchain_identity, validate_review_evidence  # noqa: F401 - re-exported


def builder_key(c, ticket):
    """Builder command for a ticket: by risk (role critical) and complexity, not only by layer.

    Configurations that define builder_routine / builder_complex / builder_critical route on those;
    older configurations without them keep using commands[role].
    """
    if ticket['role'] == 'critical':
        tier = 'builder_critical'
    else:
        tier = 'builder_' + ticket.get('complexity', 'routine')
    return tier if tier in c['commands'] else ticket['role']


def repair_builder_key(c, ticket, repair):
    """Automatic repairs of routine findings use the routine builder when one is configured."""
    if repair and repair.get('mode') == 'auto' and 'builder_routine' in c['commands']:
        return 'builder_routine'
    return builder_key(c, ticket)


def reviewer_spec_for(c, ticket, lens):
    """Reviewer command for a lens; critical tickets may escalate to a dedicated reviewer command."""
    commands = c['commands']
    if ticket.get('role') == 'critical' and 'reviewer_' + lens + '_critical' in commands:
        return commands['reviewer_' + lens + '_critical']
    return commands.get('reviewer_' + lens, commands.get('reviewer'))


def memory_tools_offered(spec):
    return isinstance(spec, dict) and '{memory_snapshot}' in spec.get('argv', [])


def builder_memory(repo, home, c, ticket, base, builder_spec, logs):
    """Select project memory for this builder and prepare its tool snapshot and outbox.

    Memory is help, not a precondition: if it cannot be read the run goes ahead without it and the
    ledger says why.
    """
    tools = memory_tools_offered(builder_spec)
    try:
        selection = project_memory.for_ticket(repo, home, c, ticket, base, tools=tools)
    except (OSError, ValueError, FactoryError) as exc:
        with connect(home) as con:
            record(con, ticket['id'], 'RUNNING', {'action': 'project_memory', 'error': str(exc)[:300]})
        selection = {'index': '', 'chosen': [], 'snapshot': [], 'ranked': [], 'tools': tools}
    if selection['index']:
        with connect(home) as con:
            record(con, ticket['id'], 'RUNNING', {'action': 'project_memory', 'selected': selection['ranked'],
                                                  'available': len(selection['snapshot']), 'tools': tools})
    if not tools:
        return selection, None
    snapshot, outbox = (logs / 'memory-snapshot.json').resolve(), (logs / 'memory-outbox').resolve()
    outbox.mkdir()
    project_memory.write_snapshot(snapshot, selection)
    return selection, {'memory_snapshot': snapshot, 'memory_outbox': outbox}


def builder_skill_tools(c, builder_spec, logs):
    """Write this run's on-demand skill catalog and outbox when the builder command offers the Skill tool."""
    if not skill_catalog.offered(builder_spec):
        return {}
    catalog, outbox = (logs / 'skill-catalog.json').resolve(), (logs / 'skill-outbox').resolve()
    outbox.mkdir()
    skill_catalog.write(catalog, skill_catalog.catalog(c))
    return {'skill_catalog': catalog, 'skill_outbox': outbox}


def ingest_skills(home, tid, outbox):
    """Record which on-demand skills the run invoked, so later prompts for the ticket pin them."""
    try:
        result = skill_catalog.read_outbox(outbox)
        if result['invoked'] or result['calls']:
            with connect(home) as con:
                record(con, tid, 'RUNNING', {'action': 'skills_invoked', **result})
    except Exception as exc:  # noqa: BLE001 - recorded on the ticket instead
        with contextlib.suppress(Exception):
            with connect(home) as con:
                record(con, tid, 'RUNNING', {'action': 'skills_invoked_error', 'outbox': str(outbox),
                                             'error': f'{type(exc).__name__}: {exc}'[:300]})


MEMORY_LOCK_WAIT_SECONDS = 30


def ingest_memory(home, tid, base, outbox):
    """Record the builder's RecordMemory proposals, whatever the outcome of its run.

    Runs under memory.lock, which the owner's memory commands also take; another builder or owner
    command holding it is waited for briefly. A failure here is recorded, never raised: it must not
    replace the builder's own outcome. The proposals stay in the run's outbox folder.
    """
    deadline = time.monotonic() + MEMORY_LOCK_WAIT_SECONDS
    try:
        while True:
            acquired = False
            try:
                with lock(home, 'memory.lock'):
                    acquired = True
                    result = project_memory.ingest_outbox(home, outbox, tid, base)
                break
            except FactoryError:
                # Only a failure to take the lock is retried; the holder may release it at any moment.
                if acquired or time.monotonic() >= deadline:
                    raise
                time.sleep(0.2)
        if result['accepted'] or result['dropped']:
            with connect(home) as con:
                record(con, tid, 'RUNNING', {'action': 'memory_proposals', **result})
    except Exception as exc:  # noqa: BLE001 - recorded on the ticket instead
        with contextlib.suppress(Exception):
            with connect(home) as con:
                record(con, tid, 'RUNNING', {'action': 'memory_proposals_error', 'outbox': str(outbox),
                                             'error': f'{type(exc).__name__}: {exc}'[:300]})


def execute_ticket(repo, home, c, ticket, base, repair=None, repair_request=None):
    tid = ticket['id']
    validate_handoff(repo, ticket, required=c.get('workflow') == 'egm')
    selected_checks = validate_policy(c, ticket)
    tools_before = toolchain_identity(c)
    with connect(home) as con:
        previous = dict(con.execute('SELECT * FROM tickets WHERE id=?', (tid,)).fetchone())
        free = refreshed(con, tid)  # rebuilding a refreshed candidate on the new base spends no attempt
    stamp = str(time.time_ns())
    work = worktree_root(home) / (tid + '-' + stamp)
    review_work = worktree_root(home) / (tid + '-review-' + stamp)
    logs = home / 'logs' / (tid + '-' + stamp)
    logs.mkdir(parents=True)
    branch = 'infra-factory/' + tid + '-' + stamp
    try:
        if previous['attempts'] >= attempt_limit(c) and not free:
            raise FactoryError('Maximum attempt budget reached: ' + str(attempt_limit(c)))
        update(home, tid, 'RUNNING', repair_request=repair_request, branch=branch, worktree=str(work), base_sha=base,
               owner_pid=os.getpid(), owner_host=socket.gethostname(), error=None, config_hash=config_hash(c),
               attempts=previous['attempts'] + (0 if free else 1), head_sha=None, review_json=None, checks_json=None, pr_url=None, handoff_json=None,
               details={'refreshed': True} if free else None)
        with GIT_LOCK:
            git(repo, 'worktree', 'add', '-b', branch, str(work), base)
            if repair_request and repair_request.get('mode') == 'auto':
                # A narrow repair starts from the verified prior candidate's tree
                # (same base) rather than rebuilding the whole ticket.
                git(work, 'restore', '--source=' + repair_request['head'], '--staged', '--worktree', '--', ':/')
        builder_spec = c['commands'][repair_builder_key(c, ticket, repair)]
        memory, extra = builder_memory(repo, home, c, ticket, base, builder_spec, logs)
        extra = {**(extra or {}), **builder_skill_tools(c, builder_spec, logs)} or None
        items = builder_items(c, ticket, previous, home, repair, builder_spec, repo=repo,
                              memory=project_memory.prompt_block(memory))
        assembled = assemble(home, c, tid, items, builder_spec, logs, tools_before, trigger='budget',
                             budget=settings(c, builder_spec)['max_history_tokens'],
                             compactor=compactor_for(home, c, tid, logs))
        try:
            builder_result = logs / 'builder-result.json'
            try:
                run_agent(builder_spec, work, logs / 'builder-prompt.txt', builder_result,
                          logs / 'builder.log', c['timeout_seconds'], assembled.text, extra=extra)
            except PromptTooLong:
                # One reactive retry with half the unpinned tokens; it does not spend an attempt.
                # A compactor that just failed is not run again: one attempt counts one failure.
                retry = assemble(home, c, tid, items, builder_spec, logs, tools_before, trigger='prompt_too_long',
                                 budget=max(1, assembled.sent_unpinned_tokens // 2),
                                 compactor=None if assembled.compactor_error is not None
                                 else compactor_for(home, c, tid, logs))
                if retry.sent_unpinned_tokens >= assembled.sent_unpinned_tokens:
                    raise FactoryError('prompt too long after reactive compaction') from None  # same prompt again
                builder_result = logs / 'builder-retry-result.json'
                try:
                    run_agent(builder_spec, work, logs / 'builder-retry-prompt.txt', builder_result,
                              logs / 'builder-retry.log', c['timeout_seconds'], retry.text, extra=extra)
                except PromptTooLong:
                    raise FactoryError('prompt too long after reactive compaction') from None
        finally:
            if extra and 'memory_outbox' in extra:
                ingest_memory(home, tid, base, extra['memory_outbox'])
            if extra and 'skill_outbox' in extra:
                ingest_skills(home, tid, extra['skill_outbox'])
        builder_routing = routing_evidence(builder_result, builder_spec)
        if builder_routing:
            with connect(home) as con:
                record(con, tid, 'RUNNING', {'action': 'builder_routing', 'command': repair_builder_key(c, ticket, repair),
                                             'routing': builder_routing})
        handoff, handoff_error = read_handoff(work)
        if handoff is not None or handoff_error is not None:
            with connect(home) as con:
                record(con, tid, 'RUNNING', {'action': 'handoff', 'handoff': handoff} if handoff is not None
                       else {'action': 'handoff_invalid', 'error': handoff_error})
        if not scoped(work, ticket, base):
            raise FactoryError('Builder produced no changes')
        with GIT_LOCK:
            git(work, 'add', '--all')
            # An empty hooks directory plus --no-verify: repository hooks must not restage
            # or amend the candidate. Scope is still checked with rename detection off.
            empty_hooks = home / 'empty-hooks'
            empty_hooks.mkdir(exist_ok=True)
            git(work, '-c', 'core.hooksPath=' + str(empty_hooks), 'commit', '--no-verify', '-m', f"{tid}: {ticket['title']}")
        head = git(work, 'rev-parse', 'HEAD')
        if dirty(work):
            raise FactoryError('Candidate checkout is dirty after commit')
        # Hooks must not introduce commits or edits outside the declared paths.
        if git(work, 'rev-parse', 'HEAD^') != base:
            raise FactoryError('Candidate is not exactly one commit above base')
        assert_committed_scope(work, ticket, base, head)
        guard_verification_inputs(work, ticket, base, head, c, source_repo=repo)
        validate_handoff(work, ticket, required=c.get('workflow') == 'egm')
        update(home, tid, 'REVIEWING', head_sha=head,
               handoff_json=json.dumps(handoff) if handoff is not None else None)
        files = diff_paths(work, base, head)
        policy = c.get('review_policy', {})
        selected_lenses = review_policy.lenses(policy, files)
        def review_lens(lens):
            checkout = Path(str(review_work) + '-' + lens)
            clone_candidate(repo, checkout, head, base)
            with VERIFY_LOCK:
                evidence = cold_checks(checkout, logs / ('cold-' + lens), c, ticket, base, head, selected_checks)
            result = logs / ('review-' + lens + '-result.json')
            reviewer_spec = reviewer_spec_for(c, ticket, lens)
            prompt = reviewer_prompt(head, base, lens, policy, result, ticket, evidence, reviewer_spec)
            run_agent(reviewer_spec, checkout, logs / ('review-' + lens + '-prompt.txt'), result,
                      logs / ('review-' + lens + '.log'), c['timeout_seconds'], prompt)
            reviewer_routing = routing_evidence(result, reviewer_spec)
            review = json.loads(result.read_text(encoding='utf-8'))
            if review.get('verdict') not in ('PASS', 'CHANGES_REQUIRED', 'INCONCLUSIVE') or not isinstance(review.get('findings'), list):
                raise FactoryError('Malformed review result')
            if review.get('reviewed_head') != head or review.get('base') != base:
                raise FactoryError('Review identity does not match exact candidate/base')
            if not isinstance(review.get('notes', []), list) or not all(isinstance(n, str) for n in review.get('notes', [])):
                raise FactoryError('Review notes must be an array of strings')
            if review['verdict'] == 'PASS' and review['findings']:
                raise FactoryError('PASS must have an empty findings array; unresolved findings require a non-PASS verdict')
            validate_review_evidence(review, evidence, ticket)
            check_evidence_files(evidence)
            if dirty(checkout) or git(checkout, 'rev-parse', 'HEAD') != head:
                raise FactoryError('Reviewer altered review checkout')
            review['artifact'] = {'file': str(result), 'sha256': sha_file(result)}
            review['evidence'] = evidence
            if reviewer_routing:
                review['routing'] = reviewer_routing
            return review
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as reviewers:
            jobs = {lens: reviewers.submit(review_lens, lens) for lens in selected_lenses}
            reviews = {lens: job.result() for lens, job in jobs.items()}
        verdicts = {r['verdict'] for r in reviews.values()}
        review = {'verdict': 'PASS' if verdicts == {'PASS'} else 'CHANGES_REQUIRED' if 'CHANGES_REQUIRED' in verdicts else 'INCONCLUSIVE',
                  'reviewed_head': head, 'base': base, 'findings': [f for r in reviews.values() for f in r['findings']], 'lenses': reviews}
        if policy.get('risk') is not None:
            checkout = Path(str(review_work) + '-risk')
            clone_candidate(repo, checkout, head, base)
            result = logs / 'risk-result.json'
            spec = c['commands']['risk_assessor']
            prompt = risk_prompt(head, base, result, ticket, files, spec)
            run_agent(spec, checkout, logs / 'risk-prompt.txt', result, logs / 'risk.log', c['timeout_seconds'], prompt)
            routing = routing_evidence(result, spec)
            risk = review_policy.assess(policy, json.loads(result.read_text(encoding='utf-8')), files, head, base,
                                        ticket['role'] == 'critical', scripted=review_policy.scripted_routing({'routing': routing}))
            if routing:
                risk['routing'] = routing
            risk['artifact'] = {'file': str(result), 'sha256': sha_file(result)}
            risk['digest'] = config_hash(risk)
            if dirty(checkout) or git(checkout, 'rev-parse', 'HEAD') != head:
                raise FactoryError('Risk assessor altered checkout')
            review['risk'] = risk
        if dirty(work) or git(work, 'rev-parse', 'HEAD') != head:
            raise FactoryError('Builder checkout changed during review')
        if git(repo, 'rev-parse', c['base_ref']) != base or dirty(repo, allow_config=True):
            raise FactoryError('Base checkout/ref changed during execution')
        if toolchain_identity(c) != tools_before:
            raise FactoryError('External commands or skill content changed during execution')
        if config_hash(config(repo)) != config_hash(c):
            raise FactoryError('Configuration changed during execution')
        checks = json.dumps({'head': head, 'policy': config_hash(c), 'cold': {k: v['evidence']['digest'] for k, v in reviews.items()}})
        if review['verdict'] != 'PASS':
            update(home, tid, 'BLOCKED', review_json=json.dumps(review), checks_json=checks, error='Review verdict: ' + review['verdict'])
        else:
            state = 'READY' if review_policy.approved(review, head, config_hash(c)) else 'AWAITING_HUMAN'
            update(home, tid, state, review_json=json.dumps(review), checks_json=checks, error=None)
            record_ticket_assets(repo, home, tid, state)
    except Exception as exc:
        update(home, tid, 'BLOCKED', error=f'{type(exc).__name__}: {exc}')


def record_ticket_assets(repo, home, tid, state):
    """Record a verified candidate's assets; a failure here is logged and never changes the ticket's state."""
    try:
        with connect(home) as con:
            record_assets(con, repo, dict(con.execute('SELECT * FROM tickets WHERE id=?', (tid,)).fetchone()))
    except Exception as exc:  # noqa: BLE001 - asset extraction is a record, not a gate
        try:
            with connect(home) as con:
                record(con, tid, state, {'action': 'assets_failed', 'error': f'{type(exc).__name__}: {exc}'[:300]})
        except Exception:  # noqa: BLE001 - the ledger itself is unavailable; the outcome stands
            pass


def select_tickets(rows, limit, waiting=None):
    """Pick dispatchable tickets; explain every PENDING ticket left behind in waiting."""
    waiting = {} if waiting is None else waiting
    states = {r['id']: r['state'] for r in rows}
    # An unmerged candidate still owns its paths: a second candidate from the same
    # base over the same files would be reviewed against code that is about to change.
    held = {r['id']: json.loads(r['ticket']).get('paths', []) for r in rows
            if reserved(r)}
    selected = []
    for row in rows:
        if row['state'] != 'PENDING':
            continue
        if row.get('hold_reason') is not None:
            waiting[row['id']] = 'ticket is held: ' + row['hold_reason']
            continue
        t = json.loads(row['ticket'])
        try:
            validate_spec(t)
        except ValueError as exc:
            waiting[row['id']] = f'invalid ticket ({exc}); add a corrected ticket that declares "supersedes": ["{row["id"]}"]'
            continue
        # Dependencies must actually be merged into the base, not merely reviewed.
        unmet = [d + '=' + str(states.get(d)) for d in t['depends_on'] if states.get(d) != 'MERGED']
        if unmet:
            waiting[row['id']] = 'dependencies not merged into base: ' + ', '.join(unmet)
            continue
        clash = [i for i, paths in held.items() if overlap(t['paths'], paths)] + [x['id'] for x in selected if overlap(t['paths'], x['paths'])]
        if clash:
            waiting[row['id']] = 'paths overlap unmerged/in-flight ticket(s): ' + ', '.join(clash)
            continue
        if len(selected) == limit:
            waiting[row['id']] = 'parallel limit reached'
            continue
        selected.append(t)
    return selected

