"""Supervised closed loop over the guarded factory commands.

Borrowed from ARTEX's planner/worker engine (see docs/ARTEX_REVIEW.md): a planner
reads the ledger, dispatches the next guarded step, and wakes again on every
change until nothing more can happen without a person. Every state change is
made by an existing factory.py subcommand in a child process, so each step keeps
its own lock, validation, evidence checks and ledger event. This module only
decides which subcommand comes next. It never approves, merges, edits
configuration, releases holds or changes its own budget.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from code_factory import goals
from code_factory.knowledge import fingerprint  # lives in knowledge; autopilot.fingerprint stays importable
from code_factory import HOME

FACTORY = HOME / 'factory.py'
# Steps that start agents (builders, reviewers, the planner). They draw on the agent-step budget.
AGENT_STEPS = ('run', 'repair', 'plan')
# Read-only child commands (status, the run preview) are bounded on their own, so the final
# inbox can still be read after the run's deadline has passed.
READ_TIMEOUT = 300
# After the deadline the controller gets SIGTERM and this long to kill its agents, record
# BLOCKED and release its lock (runtime.interrupt) before its process group is killed.
TERM_GRACE = 30
# BLOCKED errors that describe a situation a person must look at, not a retryable failure.
INSPECT_FIRST = ('publication', 'recovered stale task', 'merge ancestry lost')


def review_findings(ticket):
    review = ticket.get('review_json')
    if not isinstance(review, dict) or review.get('verdict') != 'CHANGES_REQUIRED':
        return None
    lenses = review.get('lenses') or {}
    if not isinstance(lenses, dict):
        return None
    findings = [{'lens': name, 'findings': lens.get('findings')}
                for name, lens in sorted(lenses.items())
                if isinstance(lens, dict) and lens.get('verdict') == 'CHANGES_REQUIRED' and lens.get('findings')]
    return findings or None


def findings_fingerprint(findings):
    """Fingerprint of [{lens, findings}] entries, whatever order the lenses come in (the receipt keeps the review's)."""
    return fingerprint(json.dumps(sorted(findings, key=lambda f: str(f.get('lens'))), sort_keys=True))


def stale(ticket):
    """Why an unpublished READY/AWAITING_HUMAN candidate needs a rebuild (status' verification_error), else None.

    Not stale: current evidence, a draft PR (merge or close it through GitHub), a refusal of the configuration
    gate or of an unclean base checkout (see setup_blocked: fixing the checkout helps, a rebuild would not) and
    a merge reconcile has not recorded."""
    from code_factory.runtime import SETUP_GATES, UNRECORDED_MERGE
    if ticket['state'] not in ('READY', 'AWAITING_HUMAN') or ticket.get('pr_url') or ticket.get('verification_current'):
        return None
    error = ticket.get('verification_error')
    if not isinstance(error, str) or not error or error.startswith((*SETUP_GATES, UNRECORDED_MERGE)):
        return None
    return error


SETUP_NEED = 'fix the base checkout or commit/revert the configuration'


def setup_blocked(ticket):
    """The gate's message when an unpublished READY/AWAITING_HUMAN candidate cannot be verified because the
    configuration is not committed (or differs) or the base checkout is dirty or not at base_ref; else None."""
    from code_factory.runtime import SETUP_GATES
    if ticket['state'] not in ('READY', 'AWAITING_HUMAN') or ticket.get('pr_url') or ticket.get('verification_current'):
        return None
    error = ticket.get('verification_error')
    return error if isinstance(error, str) and error.startswith(SETUP_GATES) else None


def unrecorded_merge(ticket):
    from code_factory.runtime import UNRECORDED_MERGE
    error = ticket.get('verification_error')
    return ticket['state'] in ('READY', 'AWAITING_HUMAN') and isinstance(error, str) and error.startswith(UNRECORDED_MERGE)


REVIEW_NEEDS_PERSON = 'review findings need a person ({reason}); read them, then: {command}'
ROUTINE_REMAINED = 'routine findings remained after an automatic repair; read them, then: {command}'
REPAIR_LOOP = 'repair loop: review raised the same findings again after a repair'


class Escalation(str):
    """An escalation reason that also carries the exact command it names, for the inbox's command field."""
    def __new__(cls, text, command):
        obj = super().__new__(cls, text)
        obj.command = command
        return obj


def _auto_repair_findings(con, ticket):
    """Fingerprint of the findings the automatic repair that produced the ticket's current head was for, else None.

    The current head came from that repair when the ticket's last repair event is an automatic one for an
    earlier head and no retry or refresh (both record PENDING) followed it."""
    last = None
    for row in con.execute('SELECT state, details FROM events WHERE ticket_id=? ORDER BY sequence', (ticket['id'],)):
        event = json.loads(row['details'])
        if isinstance(event, dict) and event.get('action') == 'repair':
            last = event
        elif row['state'] == 'PENDING':
            last = None
    if not last or last.get('mode') != 'auto' or last.get('head') == ticket.get('head_sha'):
        return None
    try:
        findings = json.loads(Path(last['receipt']).read_text(encoding='utf-8'))['evidence']['findings']
        return findings_fingerprint(findings)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None  # an unreadable receipt proves nothing; the planner's own loop guards still apply


def mark_repairs(con, tickets):
    """Set each ticket's `repaired` (any repair request), `auto_repaired` (a repair event with mode auto) and
    `auto_repair_findings` (see _auto_repair_findings)."""
    table = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='repair_requests'").fetchone()
    for t in tickets:
        t['repaired'] = bool(table and t.get('head_sha') and con.execute(
            'SELECT 1 FROM repair_requests WHERE ticket_id=?', (t['id'],)).fetchone())
        t['auto_repaired'], t['auto_repair_findings'] = False, None
        if t['repaired']:
            for (details,) in con.execute("SELECT details FROM events WHERE ticket_id=? AND details LIKE '%repair%'",
                                          (t['id'],)):
                event = json.loads(details)
                if isinstance(event, dict) and event.get('action') == 'repair' and event.get('mode') == 'auto':
                    t['auto_repaired'] = True
                    break
            if t['auto_repaired']:
                t['auto_repair_findings'] = _auto_repair_findings(con, t)


def plan_round(tickets, memory, *, attempt_limit, can_repair, publish, policy_approve=False, auto_policy=None):
    """Pure decision step. Returns (actions, escalations) without touching anything.

    Review findings are repaired automatically only when repair.classify accepts them under
    `auto_policy` (repair_policy.auto); every other finding goes to a person with the reason.

    actions: list of dicts {action, ticket, args, key, fingerprint?}.
    escalations: {ticket_id: reason a person is needed}.
    """
    actions, escalations = [], {}
    seen = memory.setdefault('fingerprints', {})
    attempted = memory.setdefault('attempted', {})
    for t in tickets:
        tid, state = t['id'], t['state']
        if t.get('hold_reason') is not None:
            continue
        if state in ('RUNNING', 'REVIEWING'):
            escalations[tid] = ('marked in flight with no live autopilot step; after confirming its owner exited, '
                                'run: factory.py recover --ticket ' + tid)
            continue
        if stale(t):
            # Stale evidence can never be published or signed off; rebuild it. One refresh per ticket and base:
            # each rebuild has a new head, so a head key would refresh a deterministically stale rebuild forever.
            key = 'refresh:' + tid + ':' + str(t.get('current_base'))
            if key in attempted and attempted[key] != 'ok':
                escalations[tid] = 'automatic refresh failed: ' + attempted[key]
            elif key in attempted:
                escalations[tid] = 'already refreshed once on this base: ' + stale(t)
            elif not t.get('current_base') or t.get('base_sha') == t.get('current_base'):
                # Only a moved base is not the builder's failure (D2). Anything else (a touched worktree,
                # edited evidence) needs a person; a rebuild would spend an attempt and may discard good work.
                escalations[tid] = ('stale on the base it was built on, so it was not refreshed automatically '
                                    '(a refresh would spend an attempt): ' + stale(t))
            else:
                actions.append({'action': 'refresh', 'ticket': tid, 'key': key, 'args': ['--ticket', tid]})
            continue
        if state == 'AWAITING_HUMAN' and policy_approve and t.get('head_sha') and t.get('verification_current'):
            # The controller, not autopilot, decides; a decline leaves it for a person.
            key = 'policy-approve:' + tid + ':' + t['head_sha']
            digest = ((t.get('review_json') or {}).get('risk') or {}).get('digest')
            if key not in attempted and digest:
                actions.append({'action': 'policy-approve', 'ticket': tid, 'key': key,
                                'args': ['--ticket', tid, '--head', t['head_sha'], '--risk-digest', digest, '--execute']})
            continue
        if state == 'BLOCKED':
            error = t.get('error') or ''
            if t.get('attempts', 0) >= attempt_limit:
                escalations[tid] = ('attempt budget exhausted; reject it (--expect-head ' + (t.get('head_sha') or 'none')
                                    + ' --reason "...") or add a superseding ticket. Last error: ' + error)
                continue
            if error.lower().startswith(INSPECT_FIRST):
                escalations[tid] = 'needs inspection before any retry: ' + error
                continue
            findings = review_findings(t)
            if findings and t.get('head_sha'):
                from code_factory.repair import classify  # imported here: repair imports this module
                spec = t.get('ticket') if isinstance(t.get('ticket'), dict) else {}
                decision = classify(auto_policy if can_repair else None, t['review_json'], spec)
                command = (f'factory.py repair --ticket {tid} --head {t["head_sha"]} --source review --execute'
                           if can_repair else f'factory.py retry --ticket {tid}')
                if not (can_repair and decision['auto']):
                    escalations[tid] = Escalation(
                        REVIEW_NEEDS_PERSON.format(reason=decision['reason'], command=command), command)
                    continue
                fp = findings_fingerprint(findings)
                key = 'repair:' + tid + ':' + t['head_sha']
                if t.get('auto_repair_findings') == fp:
                    # This head came from an automatic repair of these very findings: another would not help.
                    escalations[tid] = Escalation(ROUTINE_REMAINED.format(command=command), command)
                elif fp in seen.get(tid, []):
                    escalations[tid] = REPAIR_LOOP
                elif key in attempted:
                    escalations[tid] = 'repair of this candidate already attempted: ' + attempted[key]
                else:
                    actions.append({'action': 'repair', 'ticket': tid, 'key': key, 'fingerprint': fp,
                                    'args': ['--ticket', tid, '--head', t['head_sha'], '--source', 'review',
                                             '--auto', '--execute']})
                continue
            fp = fingerprint(error)
            if fp in seen.get(tid, []):
                escalations[tid] = 'failure loop: the same error recurred after an automatic retry: ' + error
            else:
                actions.append({'action': 'retry', 'ticket': tid, 'key': 'retry:' + tid + ':' + fp,
                                'fingerprint': fp, 'args': ['--ticket', tid]})
            continue
        # Repaired code is never published automatically (coordinator skill rule).
        if (state == 'READY' and publish and t.get('verification_current') and not t.get('pr_url')
                and not t.get('repaired')):
            key = 'publish:' + tid + ':' + str(t.get('head_sha'))
            if key in attempted:
                escalations[tid] = 'automatic publication failed: ' + attempted[key]
            else:
                actions.append({'action': 'publish', 'ticket': tid, 'key': key,
                                'args': ['--ticket', tid, '--execute']})
    order = {'policy-approve': 0, 'publish': 1, 'refresh': 2, 'repair': 3, 'retry': 4}
    actions.sort(key=lambda a: order[a['action']])
    return actions, escalations


def planning_items(con, c=None):
    """Owner decisions on goals and proposals, as (rank, item) pairs. Their subject is `proposal:<id>` or
    `goal:<id>`, never a ticket id; `ticket` carries the same string for consumers keyed by it.

    With the configuration `c`, an OPEN goal the planner cannot serve (no command, unreadable skill) is
    listed too: autopilot skips its planner step and keeps building tickets."""
    from code_factory import planner
    from code_factory.records import subject
    if not goals.table_exists(con):
        return []
    items = []
    missing = planner.unavailable(c) if c is not None else None

    def item(rank, kind, ident, goal_id, state, need, title, detail, command, updated):
        key = subject(kind, ident)
        items.append((rank, {'subject': key, 'ticket': key, 'goal': goal_id, 'state': state, 'need': need,
                             'title': title, 'detail': detail, 'command': command, 'updated': updated}))

    if planner._has_table(con, 'proposals'):
        for r in con.execute("SELECT p.* FROM proposals p JOIN goals g ON g.id=p.goal_id "
                             "WHERE p.state='PROPOSED' AND g.state='OPEN' ORDER BY p.id"):
            try:
                t = json.loads(r['ticket_json'])
            except ValueError:
                t = None
            t = t if isinstance(t, dict) else {}
            item(1, 'proposal', r['id'], r['goal_id'], r['state'], 'approve plan', t.get('title'),
                 f'goal {r["goal_id"]}, planner run {r["run"]}: {r["rationale"]}',
                 f'factory.py proposal approve --id {r["id"]} --reviewer "NAME" --note "..."', r['created'])
    for g in con.execute("SELECT * FROM goals WHERE state IN ('OPEN','COMPLETE_PROPOSED') ORDER BY id"):
        gid = g['id']
        objective = str(json.loads(g['goal_json']).get('objective', ''))[:200]
        if g['state'] == 'COMPLETE_PROPOSED':
            note = None
            for e in con.execute('SELECT details FROM events WHERE ticket_id=? ORDER BY sequence DESC',
                                 (subject('goal', gid),)):
                details = json.loads(e['details'])
                if details.get('action') == 'complete_proposed':
                    note = details.get('note')
                    break
            item(2, 'goal', gid, gid, g['state'], 'confirm goal complete', objective,
                 note or 'the planner reports every acceptance criterion met',
                 f'factory.py goal close --goal {gid} --reviewer "NAME" --note "..." '
                 f'(or goal reopen --goal {gid} --reviewer "NAME" --note "...")', g['updated'])
            continue
        if missing:
            item(0, 'goal', gid, gid, g['state'], 'planner unavailable', objective,
                 f'autopilot skips the planner for this goal: {missing}',
                 'configure.py --route planner=PROVIDER:MODEL:EFFORT (then autopilot plans the goal), '
                 f'or goal abandon --goal {gid} --reviewer "NAME" --note "..."', g['updated'])
            continue
        reason = planner.eligible(con, gid)
        limit = json.loads(g['goal_json']).get('max_planner_runs', goals.DEFAULT_PLANNER_RUNS)
        spent = g['planner_runs'] >= limit
        replan = (f'factory.py goal replan --goal {gid}' + (' --extra-runs 2' if spent else '')
                  + ' --reviewer "NAME" --note "..."')
        last = None  # the latest planner outcome, unless the owner has asked for a new plan since
        for e in con.execute('SELECT details, at FROM events WHERE ticket_id=? ORDER BY sequence DESC',
                             (subject('goal', gid),)):
            details = json.loads(e['details'])
            if details.get('action') in ('planner_failed', 'planner_result', 'planner_run', *planner.OWNER_REPLANS):
                last = (details, e['at'])
                break
        if last is None or (last[0]['action'] in planner.OWNER_REPLANS and not spent):
            continue
        details, at = last
        if details['action'] == 'planner_failed':
            item(0, 'goal', gid, gid, g['state'], 'planner failed', objective,
                 f'planner run {details.get("run")} failed: {details.get("error")}'
                 + (f'; planner budget spent: {g["planner_runs"]} of {limit} runs' if spent else ''),
                 f'{replan} (the planner waits until the goal changes; or goal abandon --goal {gid} '
                 '--reviewer "NAME" --note "..." to stop)', at)
            continue
        # A stall: the planner cannot run, and nothing approved or in flight will change the goal by itself.
        busy = any(r['state'] in ('PENDING', 'RUNNING', 'REVIEWING', 'READY', 'AWAITING_HUMAN')
                   for r, _ in planner._goal_tickets(con, gid))
        if not spent and (reason is None or not reason.startswith('Nothing changed') or busy):
            continue
        if details['action'] == 'planner_result':
            outcome = f'planner run {details.get("run")} proposed {details.get("proposed")}, {details.get("invalid")} invalid'
            if details.get('first_invalid'):
                outcome += f' (first: {details["first_invalid"]})'
            if details.get('complete_ignored'):
                outcome += f'; complete ignored: {details["complete_ignored"]}'
        elif details['action'] == 'planner_run':
            outcome = f'planner run {details.get("run")}: no outcome recorded'
        else:
            outcome = f'the owner asked for a new plan ({details["action"]})'
        if spent:
            outcome += (f'; planner budget spent: {g["planner_runs"]} of {limit} runs. The planner will not run '
                        'again for this goal until you grant more runs.')
        else:
            outcome += '. The goal is OPEN and nothing approved or in flight will change it, so the planner waits.'
        item(2, 'goal', gid, gid, g['state'], 'planner idle', objective, outcome,
             f'{replan} (or add a ticket for goal {gid}, or goal abandon --goal {gid} --reviewer "NAME" --note "...")',
             at)
    return items


def inbox(tickets, escalations, waiting=None, notes=None, planning=(), context=()):
    """Everything that needs a person, with the next command, most urgent first.

    `planning` holds (rank, item) pairs from planning_items: goal and proposal decisions.
    `context` holds (rank, item) pairs from context_window.inbox_items: open context breakers."""
    waiting, notes = waiting or {}, notes or {}
    items = list(planning) + list(context)
    for t in tickets:
        tid, state = t['id'], t['state']
        if t.get('hold_reason') is not None:
            items.append((1, {'ticket': tid, 'state': state, 'need': 'release hold',
                              'detail': t['hold_reason'],
                              'command': f'factory.py release --ticket {tid} --hold-version {t.get("hold_version")} --reason "..."'}))
        elif tid in escalations:
            head = t.get('head_sha') or 'none'
            if state in ('READY', 'AWAITING_HUMAN'):
                # retry refuses anything but BLOCKED; refresh rebuilds the candidate once its cause is fixed.
                command = (f'factory.py status (inspect {tid}); once the cause is fixed, factory.py refresh --ticket {tid}, '
                           f'or factory.py reject --ticket {tid} --expect-head {head} --reason "..."')
            elif state in ('RUNNING', 'REVIEWING'):
                command = f'factory.py recover --ticket {tid} (after confirming its owner exited)'
            elif getattr(escalations[tid], 'command', None):
                command = escalations[tid].command  # review findings: the exact command the reason names
            else:
                command = (f'factory.py status (inspect {tid}), then retry, reject (--expect-head {head} '
                           f'--reason "...") or add a superseding ticket')
            items.append((0, {'ticket': tid, 'state': state, 'need': 'diagnose', 'detail': escalations[tid],
                              'command': command}))
        elif setup_blocked(t):
            from code_factory.runtime import CONFIG_GATE
            if setup_blocked(t).startswith(CONFIG_GATE):
                command = ('commit or revert .infra-factory/config.json through your normal review, '
                           'then factory.py status')
            else:
                command = ('in the base checkout, remove or commit stray changes (git status) and check out '
                           'base_ref, then factory.py status')
            items.append((1, {'ticket': tid, 'state': state, 'need': SETUP_NEED, 'detail': setup_blocked(t),
                              'command': command}))
        elif stale(t):
            items.append((2, {'ticket': tid, 'state': state, 'need': 'rebuild against current base',
                              'detail': stale(t),
                              'command': f'factory.py refresh --ticket {tid} (or rerun autopilot with --execute)'}))
        elif unrecorded_merge(t):
            items.append((2, {'ticket': tid, 'state': state, 'need': 'record merge', 'detail': t['verification_error'],
                              'command': 'factory.py reconcile --execute (or rerun autopilot with --execute)'}))
        elif state == 'AWAITING_HUMAN':
            digest = ((t.get('review_json') or {}).get('risk') or {}).get('digest')
            items.append((1, {'ticket': tid, 'state': state, 'need': 'human risk review',
                              'detail': notes.get(tid) or 'checks and reviews passed; the risk policy requires a person',
                              'command': f'factory.py approve --ticket {tid} --head {t.get("head_sha")} '
                                         f'--risk-digest {digest} --reviewer "NAME" --note "..."'}))
        elif state == 'READY' and t.get('pr_url'):
            items.append((2, {'ticket': tid, 'state': state, 'need': 'review and merge draft PR',
                              'detail': t['pr_url'], 'command': 'merge through your normal protected review'}))
        elif state == 'READY' and t.get('repaired'):
            items.append((2, {'ticket': tid, 'state': state, 'need': 'review repaired candidate, then publish',
                              'detail': ('produced by an automatic repair' if t.get('auto_repaired') else
                                         'produced by a repair') + '; verified candidate ' + str(t.get('head_sha')),
                              'command': f'factory.py publish --ticket {tid} --execute'}))
        elif state == 'READY':
            items.append((2, {'ticket': tid, 'state': state, 'need': 'publish or merge',
                              'detail': 'verified candidate ' + str(t.get('head_sha')),
                              'command': f'factory.py publish --ticket {tid} --execute (or rerun autopilot with --publish)'}))
        elif state == 'PENDING' and tid in waiting:
            items.append((3, {'ticket': tid, 'state': state, 'need': 'nothing yet (waiting)',
                              'detail': waiting[tid], 'command': None}))
    return [item for _, item in sorted(items, key=lambda x: (x[0], x[1]['ticket']))]


class Autopilot:
    def __init__(self, repo, home, c, *, execute, publish, max_rounds, max_steps, max_minutes, out=print):
        from code_factory.runtime import attempt_limit
        self.repo, self.home, self.c = Path(repo), Path(home), c
        self.execute, self.publish = execute, publish
        self.max_rounds, self.max_steps, self.max_minutes = max_rounds, max_steps, max_minutes
        self.attempt_limit = attempt_limit(c)
        self.can_repair = c.get('repair_policy') is not None
        self.auto_policy = (c.get('repair_policy') or {}).get('auto')
        # A standing policy decides only when it is the committed configuration (finding 01).
        self.policy_approve = c.get('approval_policy') is not None and self.config_committed()
        self.state_dir = self.home / 'autopilot'
        self.out = out
        self.started = time.monotonic()
        # One monotonic deadline for the whole run: no child command outlives it (review 4.4).
        self.deadline = self.started + max_minutes * 60
        self.steps = 0

    def config_committed(self):
        from code_factory.runtime import FactoryError, require_committed_config
        try:
            require_committed_config(self.repo, self.c)
        except FactoryError:
            return False
        return True

    # Persistence: memory survives runs so a second autopilot cannot re-enter a known loop.
    def load_memory(self):
        path = self.state_dir / 'memory.json'
        if path.exists():
            data = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                return data
        return {'fingerprints': {}, 'attempted': {}, 'escalations': {}}

    def save_memory(self, memory):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.state_dir / 'memory.json.tmp'
        tmp.write_text(json.dumps(memory, indent=2, sort_keys=True), encoding='utf-8')
        tmp.replace(self.state_dir / 'memory.json')

    def journal(self, event):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        event = {'at': time.time(), **event}
        with (self.state_dir / 'journal.jsonl').open('a', encoding='utf-8') as f:
            f.write(json.dumps(event, sort_keys=True) + '\n')
        self.out(json.dumps(event, sort_keys=True))

    def factory(self, action, *args, timeout=READ_TIMEOUT):
        """Run one factory subcommand, bounded by `timeout` seconds.

        On expiry the child gets SIGTERM first: its interrupt handler kills the agents it owns,
        records the ticket BLOCKED and releases the lock. After TERM_GRACE its whole process
        group is killed. Raises StepTimeout with whatever output the child wrote.
        """
        argv = [sys.executable, str(FACTORY), action, '--repo', str(self.repo), *args]
        posix = os.name == 'posix'
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                             text=True, encoding='utf-8', errors='replace', start_new_session=posix,
                             creationflags=0 if posix else subprocess.CREATE_NEW_PROCESS_GROUP)
        try:
            stdout, stderr = p.communicate(timeout=max(0.0, timeout))
        except subprocess.TimeoutExpired:
            stdout, stderr = _stop(p)
            raise StepTimeout(action, timeout, (stderr or stdout or '').strip()[-1500:]) from None
        except BaseException:
            _stop(p)
            raise
        return p.returncode, stdout, stderr

    def remaining(self):
        return self.deadline - time.monotonic()

    def tickets(self):
        code, stdout, stderr = self.factory('status')
        if code != 0:
            raise RuntimeError('status failed: ' + stderr.strip()[-2000:])
        data = json.loads(stdout)
        tickets = data['tickets']
        for t in tickets:
            t['current_base'] = data.get('base')
        from code_factory.records import connect
        with connect(self.home) as con:
            mark_repairs(con, tickets)
        return tickets

    def planner_actions(self):
        """One plan step for each OPEN goal the planner may run for now (planner.eligible)."""
        from code_factory import planner
        from code_factory.records import connect
        if planner.unavailable(self.c):
            return []  # listed in the inbox as 'planner unavailable'; ticket work goes on
        with connect(self.home) as con:
            if not goals.table_exists(con):
                return []
            ids = [r['id'] for r in con.execute("SELECT id FROM goals WHERE state='OPEN' ORDER BY id").fetchall()]
            return [{'action': 'plan', 'ticket': 'goal:' + gid, 'key': 'plan:' + gid,
                     'args': ['--goal', gid, '--execute']} for gid in ids if planner.eligible(con, gid) is None]

    def planning(self):
        from code_factory.records import connect
        with connect(self.home) as con:
            return planning_items(con, self.c)

    def context(self):
        from code_factory.context_window import inbox_items
        from code_factory.records import connect
        with connect(self.home) as con:
            return inbox_items(con, self.c)

    def run_preview(self):
        code, stdout, stderr = self.factory('run', '--limit', str(self.c['max_parallel']))
        if code != 0:
            return None, {}, (stderr or stdout).strip()[-2000:]
        preview = json.loads(stdout.splitlines()[0])
        return preview['selected'], preview['waiting'], None

    def budget_left(self):
        """Reason the budget forbids starting another agent step, else None.

        Like ARTEX's wrap-up reserve, a step is only started when the remaining
        wall-clock time can cover one full agent timeout.
        """
        if self.steps >= self.max_steps:
            return f'agent-step budget used ({self.steps}/{self.max_steps})'
        remaining = self.remaining()
        if remaining < self.c['timeout_seconds']:
            return f'time budget cannot cover another step ({int(remaining)}s left, step timeout {self.c["timeout_seconds"]}s)'
        return None

    def step(self, rnd, memory, action):
        if action['action'] in AGENT_STEPS:
            self.steps += 1
        remaining = self.remaining()
        if remaining <= 0:
            raise StepTimeout(action['action'], 0, 'the run deadline passed before the step started')
        try:
            code, stdout, stderr = self.factory(action['action'], *action['args'], timeout=remaining)
        except StepTimeout as exc:
            if action['action'] != 'retry':
                memory['attempted'][action['key']] = 'interrupted at the run deadline'
            self.save_memory(memory)
            self.journal({'event': 'timeout', 'round': rnd, 'action': action['action'], 'ticket': action.get('ticket'),
                          'after_seconds': round(exc.timeout, 1), 'detail': exc.detail or None})
            raise
        tail = (stderr or stdout).strip()[-1500:]
        if 'fingerprint' in action:
            memory['fingerprints'].setdefault(action['ticket'], []).append(action['fingerprint'])
        if action['action'] != 'retry':
            memory['attempted'][action['key']] = 'ok' if code == 0 else (tail or f'exit {code}')
        self.save_memory(memory)
        self.journal({'event': 'step', 'round': rnd, 'action': action['action'], 'ticket': action.get('ticket'),
                      'returncode': code, 'detail': tail if code else None})
        return code

    def loop(self):
        memory = self.load_memory()
        self.rnd, self.waiting = 0, {}
        try:
            stop = self.rounds(memory)
        except StepTimeout as exc:
            stop = f'time budget expired during {exc.action}; the step was interrupted (see journal)'
        return self.finish(memory, stop)

    def rounds(self, memory):
        stop, escalations = None, {}
        rnd = 0
        while stop is None:
            rnd += 1
            self.rnd = rnd
            if rnd > self.max_rounds:
                stop = f'round budget used ({self.max_rounds})'
                break
            if self.execute:
                # Record manual merges (and lost ones) first, so the plan never acts on a merged
                # candidate and a final merge with nothing waiting is still written down.
                code = self.step(rnd, memory, {'action': 'reconcile', 'ticket': None, 'key': 'reconcile',
                                               'args': ['--execute']})
                if code != 0:
                    stop = 'reconcile refused by the controller; see journal'
                    break
            tickets = self.tickets()
            actions, escalations = plan_round(tickets, memory, attempt_limit=self.attempt_limit,
                                              can_repair=self.can_repair, publish=self.publish, auto_policy=self.auto_policy,
                                              policy_approve=self.policy_approve)
            selected, waiting, refused = self.run_preview()
            self.waiting = waiting
            plan = [a['action'] + ' ' + a['ticket'] for a in actions] + (['run ' + ','.join(selected)] if selected else [])
            plan += [a['action'] + ' ' + a['ticket'] for a in self.planner_actions()]
            self.journal({'event': 'plan', 'round': rnd, 'actions': plan, 'escalations': escalations,
                          'run_refused': refused})
            if not self.execute:
                stop = 'preview only (pass --execute to act)'
                break
            acted = False
            for action in actions:
                if action['action'] in AGENT_STEPS:
                    reason = self.budget_left()
                    if reason:
                        stop = reason
                        break
                self.step(rnd, memory, action)
                acted = True
            if stop:
                break
            # Retries and repairs change which tickets are runnable, so ask again.
            selected, waiting, refused = self.run_preview() if acted else (selected, waiting, refused)
            self.waiting = waiting
            if refused:
                stop = 'run refused: ' + refused
                break
            if selected:
                reason = self.budget_left()
                if reason:
                    stop = reason
                    break
                code = self.step(rnd, memory, {'action': 'run', 'ticket': ','.join(selected), 'key': 'run',
                                               'args': ['--execute', '--no-auto-repair', '--limit',
                                                        str(self.c['max_parallel'])]})
                acted = True
                # Exit 1 means a ticket failed (handled next round); anything else is a
                # controller refusal that repeating cannot fix.
                if code not in (0, 1):
                    stop = 'run refused by the controller; see journal'
                    break
            # The planner wakes after this round's ticket work, so it sees settled outcomes. Eligibility
            # rechecks the ledger: work in flight, pending proposals or an unchanged goal keep it asleep.
            for action in self.planner_actions():
                reason = self.budget_left()
                if reason:
                    stop = reason
                    break
                code = self.step(rnd, memory, action)
                acted = True
                # Exit 1 is a counted planner failure, shown in the inbox; anything else is a refusal.
                if code not in (0, 1):
                    stop = 'planner refused by the controller; see journal'
                    break
            if stop:
                break
            if not acted:
                stop = 'quiescent: nothing more can proceed without a person'
        return stop

    def finish(self, memory, stop):
        rnd, waiting = self.rnd, self.waiting
        final = self.tickets()
        _, escalations = plan_round(final, json.loads(json.dumps(memory)), attempt_limit=self.attempt_limit,
                                    can_repair=self.can_repair, publish=self.publish, auto_policy=self.auto_policy,
                                              policy_approve=self.policy_approve)
        memory['escalations'] = escalations
        if self.execute:
            self.save_memory(memory)
        items = inbox(final, escalations, waiting, policy_notes(final, memory), self.planning(), self.context()) + memory_inbox(self.repo, self.home, self.c)
        summary = {'event': 'stop', 'reason': stop, 'rounds': rnd, 'agent_steps': self.steps,
                   'states': {t['id']: t['state'] for t in final}, 'inbox': items}
        self.journal(summary)
        return 0 if stop.startswith(('quiescent', 'preview')) else 3


def policy_notes(tickets, memory):
    """Why the standing policy declined each AWAITING_HUMAN candidate it already tried."""
    attempted = memory.get('attempted', {})
    notes = {}
    for t in tickets:
        reason = attempted.get('policy-approve:' + t['id'] + ':' + str(t.get('head_sha')))
        if t['state'] == 'AWAITING_HUMAN' and reason and reason != 'ok':
            notes[t['id']] = reason.splitlines()[-1].replace('factory: ', '')
    return notes


def memory_inbox(repo, home, c):
    """Project-memory items for the inbox (proposals, unrecorded edits, memories whose files moved on).

    Listed after every ticket item; an unreadable memory folder never hides the ticket inbox.
    """
    from code_factory import project_memory
    from code_factory.runtime import git
    if not project_memory.root(home).is_dir():
        return []
    try:
        return project_memory.inbox_items(repo, home, c, git(repo, 'rev-parse', c['base_ref']))
    except Exception as exc:   # noqa: BLE001 - the ticket inbox must still be shown
        return [{'memory': None, 'need': 'memory folder unreadable', 'detail': str(exc)[:300],
                 'command': 'factory.py memory list'}]


def show_inbox(repo, home, c, out=print):
    pilot = Autopilot(repo, home, c, execute=False, publish=False, max_rounds=1, max_steps=0, max_minutes=0, out=out)
    memory = pilot.load_memory()
    tickets = pilot.tickets()
    _, escalations = plan_round(tickets, memory, attempt_limit=pilot.attempt_limit,
                                can_repair=pilot.can_repair, publish=False, auto_policy=pilot.auto_policy)
    _, waiting, _ = pilot.run_preview()
    items = inbox(tickets, escalations, waiting, policy_notes(tickets, memory), pilot.planning(), pilot.context()) + memory_inbox(repo, home, c)
    out(json.dumps({'inbox': items}, indent=2))
    return 0


class StepTimeout(Exception):
    """A child factory command outlived the time it was given and was stopped."""

    def __init__(self, action, timeout, detail):
        super().__init__(f'{action} exceeded {timeout:.0f}s')
        self.action, self.timeout, self.detail = action, timeout, detail


def _stop(p):
    """Stop a child started in its own process group: SIGTERM, TERM_GRACE seconds, then kill the group."""
    if p.poll() is None:
        try:
            if os.name == 'posix':
                os.killpg(p.pid, signal.SIGTERM)
            else:
                p.send_signal(signal.CTRL_BREAK_EVENT)
        except (ProcessLookupError, OSError):
            pass
    try:
        return p.communicate(timeout=TERM_GRACE)
    except subprocess.TimeoutExpired:
        if os.name == 'posix':
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            p.kill()
        return p.communicate()
