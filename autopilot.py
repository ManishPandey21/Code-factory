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
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

FACTORY = Path(__file__).resolve().with_name('factory.py')
# Steps that start builder/reviewer agents. They draw on the agent-step budget.
AGENT_STEPS = ('run', 'repair')
# BLOCKED errors that describe a situation a person must look at, not a retryable failure.
INSPECT_FIRST = ('publication', 'recovered stale task')


def fingerprint(text):
    """Stable identity of a failure across attempts: ids, hashes, paths and numbers removed."""
    text = (text or '').lower()
    text = re.sub(r'[0-9a-f]{7,64}', '<hex>', text)
    text = re.sub(r'(?:[a-z]:)?[/\\][^\s\'"]+', '<path>', text)
    text = re.sub(r'\d+(?:\.\d+)?', '<n>', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]


def review_findings(ticket):
    review = ticket.get('review_json')
    if not isinstance(review, dict) or review.get('verdict') != 'CHANGES_REQUIRED':
        return None
    findings = [{'lens': name, 'findings': lens.get('findings')}
                for name, lens in sorted((review.get('lenses') or {}).items())
                if isinstance(lens, dict) and lens.get('verdict') == 'CHANGES_REQUIRED' and lens.get('findings')]
    return findings or None


def plan_round(tickets, memory, *, attempt_limit, can_repair, publish, policy_approve=False):
    """Pure decision step. Returns (actions, escalations) without touching anything.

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
        if state == 'AWAITING_HUMAN' and policy_approve and t.get('head_sha'):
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
                escalations[tid] = 'attempt budget exhausted; reject it or add a superseding ticket. Last error: ' + error
                continue
            if error.lower().startswith(INSPECT_FIRST):
                escalations[tid] = 'needs inspection before any retry: ' + error
                continue
            findings = review_findings(t)
            if findings and can_repair and t.get('head_sha'):
                fp = fingerprint(json.dumps(findings, sort_keys=True))
                key = 'repair:' + tid + ':' + t['head_sha']
                if fp in seen.get(tid, []):
                    escalations[tid] = 'repair loop: review raised the same findings again after a repair'
                elif key in attempted:
                    escalations[tid] = 'repair of this candidate already attempted: ' + attempted[key]
                else:
                    actions.append({'action': 'repair', 'ticket': tid, 'key': key, 'fingerprint': fp,
                                    'args': ['--ticket', tid, '--head', t['head_sha'], '--source', 'review', '--execute']})
                continue
            fp = fingerprint(error)
            if fp in seen.get(tid, []):
                escalations[tid] = 'failure loop: the same error recurred after an automatic retry: ' + error
            else:
                actions.append({'action': 'retry', 'ticket': tid, 'key': 'retry:' + tid + ':' + fp,
                                'fingerprint': fp, 'args': ['--ticket', tid]})
            continue
        # Repaired code is never published automatically (coordinator skill rule).
        if state == 'READY' and publish and not t.get('pr_url') and not t.get('repaired'):
            key = 'publish:' + tid + ':' + str(t.get('head_sha'))
            if key in attempted:
                escalations[tid] = 'automatic publication failed: ' + attempted[key]
            else:
                actions.append({'action': 'publish', 'ticket': tid, 'key': key,
                                'args': ['--ticket', tid, '--execute']})
    order = {'policy-approve': 0, 'publish': 1, 'repair': 2, 'retry': 3}
    actions.sort(key=lambda a: order[a['action']])
    return actions, escalations


def inbox(tickets, escalations, waiting=None, notes=None):
    """Everything that needs a person, with the next command, most urgent first."""
    waiting, notes = waiting or {}, notes or {}
    items = []
    for t in tickets:
        tid, state = t['id'], t['state']
        if t.get('hold_reason') is not None:
            items.append((1, {'ticket': tid, 'state': state, 'need': 'release hold',
                              'detail': t['hold_reason'],
                              'command': f'factory.py release --ticket {tid} --hold-version {t.get("hold_version")} --reason "..."'}))
        elif tid in escalations:
            items.append((0, {'ticket': tid, 'state': state, 'need': 'diagnose', 'detail': escalations[tid],
                              'command': f'factory.py status (inspect {tid}), then retry, reject or add a superseding ticket'}))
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
                              'detail': 'produced by an automatic repair; verified candidate ' + str(t.get('head_sha')),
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
        from runtime import attempt_limit
        self.repo, self.home, self.c = Path(repo), Path(home), c
        self.execute, self.publish = execute, publish
        self.max_rounds, self.max_steps, self.max_minutes = max_rounds, max_steps, max_minutes
        self.attempt_limit = attempt_limit(c)
        self.can_repair = c.get('repair_policy') is not None
        self.policy_approve = c.get('approval_policy') is not None
        self.state_dir = self.home / 'autopilot'
        self.out = out
        self.started = time.monotonic()
        self.steps = 0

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

    def factory(self, action, *args):
        argv = [sys.executable, str(FACTORY), action, '--repo', str(self.repo), *args]
        p = subprocess.run(argv, capture_output=True, text=True, encoding='utf-8', errors='replace')
        return p.returncode, p.stdout, p.stderr

    def tickets(self):
        code, stdout, stderr = self.factory('status')
        if code != 0:
            raise RuntimeError('status failed: ' + stderr.strip()[-2000:])
        tickets = json.loads(stdout)['tickets']
        from records import connect
        with connect(self.home) as con:
            table = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='repair_requests'").fetchone()
            for t in tickets:
                t['repaired'] = bool(table and t.get('head_sha') and con.execute(
                    'SELECT 1 FROM repair_requests WHERE ticket_id=?', (t['id'],)).fetchone())
        return tickets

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
        remaining = self.max_minutes * 60 - (time.monotonic() - self.started)
        if remaining < self.c['timeout_seconds']:
            return f'time budget cannot cover another step ({int(remaining)}s left, step timeout {self.c["timeout_seconds"]}s)'
        return None

    def step(self, rnd, memory, action):
        if action['action'] in AGENT_STEPS:
            self.steps += 1
        code, stdout, stderr = self.factory(action['action'], *action['args'])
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
        stop, waiting, escalations = None, {}, {}
        rnd = 0
        while stop is None:
            rnd += 1
            if rnd > self.max_rounds:
                stop = f'round budget used ({self.max_rounds})'
                break
            tickets = self.tickets()
            actions, escalations = plan_round(tickets, memory, attempt_limit=self.attempt_limit,
                                              can_repair=self.can_repair, publish=self.publish,
                                              policy_approve=self.policy_approve)
            selected, waiting, refused = self.run_preview()
            plan = [a['action'] + ' ' + a['ticket'] for a in actions] + (['run ' + ','.join(selected)] if selected else [])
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
            if refused:
                stop = 'run refused: ' + refused
                break
            if selected:
                reason = self.budget_left()
                if reason:
                    stop = reason
                    break
                code = self.step(rnd, memory, {'action': 'run', 'ticket': ','.join(selected), 'key': 'run',
                                               'args': ['--execute', '--limit', str(self.c['max_parallel'])]})
                acted = True
                # Exit 1 means a ticket failed (handled next round); anything else is a
                # controller refusal that repeating cannot fix.
                if code not in (0, 1):
                    stop = 'run refused by the controller; see journal'
                    break
            if not acted:
                stop = 'quiescent: nothing more can proceed without a person'
        final = self.tickets()
        _, escalations = plan_round(final, json.loads(json.dumps(memory)), attempt_limit=self.attempt_limit,
                                    can_repair=self.can_repair, publish=self.publish,
                                              policy_approve=self.policy_approve)
        memory['escalations'] = escalations
        if self.execute:
            self.save_memory(memory)
        items = inbox(final, escalations, waiting, policy_notes(final, memory)) + memory_inbox(self.repo, self.home, self.c)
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
    import project_memory
    from runtime import git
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
                                can_repair=pilot.can_repair, publish=False)
    _, waiting, _ = pilot.run_preview()
    items = inbox(tickets, escalations, waiting, policy_notes(tickets, memory)) + memory_inbox(repo, home, c)
    out(json.dumps({'inbox': items}, indent=2))
    return 0
