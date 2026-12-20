import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from autopilot import fingerprint, inbox, plan_round
import test_assurance
import test_factory


def ticket(id, state, **extra):
    return {'id': id, 'state': state, 'attempts': extra.pop('attempts', 1), 'hold_reason': None, **extra}


class PlanTests(unittest.TestCase):
    def plan(self, tickets, memory=None, **kw):
        opts = {'attempt_limit': 3, 'can_repair': False, 'publish': False, **kw}
        return plan_round(tickets, memory if memory is not None else {}, **opts)

    def test_fingerprint_ignores_shas_paths_and_numbers(self):
        a = fingerprint('Check failed at /tmp/a1/repo/x.py for ' + 'a' * 40 + ' after 12.5s')
        b = fingerprint('check failed at /var/other/y.py for ' + 'b' * 40 + ' after 3s')
        self.assertEqual(a, b)
        self.assertNotEqual(a, fingerprint('Outside declared scope'))

    def test_first_failure_retries_and_repeat_escalates(self):
        t = ticket('A', 'BLOCKED', error='Check failed: exit 4')
        actions, esc = self.plan([t])
        self.assertEqual([a['action'] for a in actions], ['retry'])
        memory = {'fingerprints': {'A': [actions[0]['fingerprint']]}}
        actions, esc = self.plan([dict(t, error='Check failed: exit 5')], memory)
        self.assertEqual(actions, [])
        self.assertIn('failure loop', esc['A'])

    def test_exhausted_inspect_first_held_and_inflight_are_never_touched(self):
        tickets = [ticket('A', 'BLOCKED', attempts=3, error='x'),
                   ticket('B', 'BLOCKED', error='Publication partial: branch was pushed'),
                   ticket('C', 'BLOCKED', error='x', hold_reason='owner paused'),
                   ticket('D', 'RUNNING'),
                   ticket('E', 'BLOCKED', error='Recovered stale task; inspect retained worktree')]
        actions, esc = self.plan(tickets)
        self.assertEqual(actions, [])
        self.assertEqual(set(esc), {'A', 'B', 'D', 'E'})

    def test_reject_commands_carry_the_real_head(self):
        head = 'f' * 40
        tickets = [ticket('A', 'BLOCKED', attempts=3, error='x', head_sha=head),
                   ticket('B', 'BLOCKED', attempts=3, error='x', head_sha=None)]
        _, esc = self.plan(tickets)
        self.assertIn('--expect-head ' + head, esc['A'])
        self.assertIn('--expect-head none', esc['B'])
        items = {i['ticket']: i for i in inbox(tickets, esc)}
        self.assertIn('--expect-head ' + head, items['A']['command'])
        self.assertIn('--expect-head none', items['B']['command'])
        for i in items.values():
            self.assertNotIn('--expect-head HEAD', i['detail'] + i['command'])

    def test_review_findings_prefer_repair_once_per_candidate(self):
        review = {'verdict': 'CHANGES_REQUIRED', 'lenses': {'spec': {'verdict': 'CHANGES_REQUIRED', 'findings': ['missing test']}}}
        t = ticket('A', 'BLOCKED', error='review', head_sha='c' * 40, review_json=review)
        actions, _ = self.plan([t], can_repair=True)
        self.assertEqual(actions[0]['action'], 'repair')
        self.assertIn('c' * 40, actions[0]['args'])
        memory = {'attempted': {actions[0]['key']: 'ok'}}
        actions, esc = self.plan([t], memory, can_repair=True)
        self.assertEqual(actions, [])
        self.assertIn('already attempted', esc['A'])

    def test_publish_is_opt_in_and_precedes_agent_work(self):
        tickets = [ticket('A', 'BLOCKED', error='e'), ticket('B', 'READY', head_sha='d' * 40, verification_current=True)]
        self.assertEqual([a['action'] for a in self.plan(tickets)[0]], ['retry'])
        self.assertEqual([a['action'] for a in self.plan(tickets, publish=True)[0]], ['publish', 'retry'])

    def test_stale_candidate_is_not_published_or_recommended(self):
        stale = 'Base changed or is dirty; fresh review/checks required'
        b = ticket('B', 'READY', head_sha='d' * 40, verification_current=False, verification_error=stale)
        actions, esc = self.plan([b], publish=True)
        self.assertEqual([a['action'] + ' ' + a['ticket'] for a in actions], ['refresh B'])
        self.assertEqual(actions[0]['args'], ['--ticket', 'B'])
        self.assertEqual(esc, {})
        item = inbox([b], esc)[0]
        self.assertTrue(item['need'].startswith('rebuild'), item)
        self.assertEqual(item['detail'], stale)
        self.assertIn('factory.py refresh --ticket B', item['command'])
        # A stale risk gate is rebuilt too, never signed off under the standing policy.
        a = ticket('A', 'AWAITING_HUMAN', head_sha='a' * 40, verification_current=False, verification_error=stale,
                   review_json={'risk': {'digest': 'x'}})
        actions, _ = self.plan([a], policy_approve=True)
        self.assertEqual([x['action'] for x in actions], ['refresh'])
        self.assertTrue(inbox([a], {})[0]['need'].startswith('rebuild'))
        # One refresh per ticket and base: a failed one, or a rebuild (new head) stale again on the same base,
        # goes to a person instead of looping.
        b = dict(b, current_base='e' * 40)
        actions, _ = self.plan([b], publish=True)
        self.assertEqual(actions[0]['key'], 'refresh:B:' + 'e' * 40)
        memory = {'attempted': {'refresh:B:' + 'e' * 40: 'factory: Base checkout must be clean'}}
        actions, esc = self.plan([b], memory, publish=True)
        self.assertEqual(actions, [])
        self.assertIn('automatic refresh failed', esc['B'])
        memory = {'attempted': {'refresh:B:' + 'e' * 40: 'ok'}}
        actions, esc = self.plan([dict(b, head_sha='9' * 40)], memory, publish=True)
        self.assertEqual(actions, [])
        self.assertIn('stale again', esc['B'])
        # A new base is a new chance.
        actions, _ = self.plan([dict(b, current_base='7' * 40)], memory, publish=True)
        self.assertEqual([x['action'] for x in actions], ['refresh'])

    def test_config_gate_or_unrecorded_merge_is_not_stale(self):
        from runtime import CONFIG_GATE, UNRECORDED_MERGE
        for error in (CONFIG_GATE[0] + ' at ' + 'f' * 40 + '; commit it', CONFIG_GATE[1] + ' at HEAD; commit it'):
            b = ticket('B', 'READY', head_sha='d' * 40, verification_current=False, verification_error=error)
            self.assertEqual(self.plan([b], publish=True), ([], {}))
            self.assertEqual(inbox([b], {})[0]['need'], 'publish or merge')
        b = ticket('B', 'READY', head_sha='d' * 40, verification_current=False,
                   verification_error=UNRECORDED_MERGE + '; run factory.py reconcile --execute')
        self.assertEqual(self.plan([b], publish=True), ([], {}))
        item = inbox([b], {})[0]
        self.assertEqual(item['need'], 'record merge')
        self.assertIn('reconcile --execute', item['command'])

    def test_config_gate_messages_carry_the_prefixes(self):
        import tempfile, subprocess
        from runtime import CONFIG_GATE, FactoryError, require_committed_config
        with tempfile.TemporaryDirectory() as tmp:
            git = ['git', '-C', tmp, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid']
            subprocess.check_call(git[:3] + ['init', '-q'])
            subprocess.check_call(git + ['commit', '-q', '--allow-empty', '-m', 'empty'])
            with self.assertRaises(FactoryError) as caught:
                require_committed_config(Path(tmp), {'x': 1})
            self.assertTrue(str(caught.exception).startswith(CONFIG_GATE[0]))

    def test_repaired_candidate_is_not_published_automatically(self):
        t = ticket('A', 'READY', head_sha='e' * 40, repaired=True)
        self.assertEqual(self.plan([t], publish=True)[0], [])
        self.assertEqual(inbox([t], {})[0]['need'], 'review repaired candidate, then publish')

    def test_never_plans_approval_merge_or_release(self):
        tickets = [ticket('A', 'AWAITING_HUMAN'), ticket('B', 'READY', pr_url='https://x/pull/1'),
                   ticket('C', 'MERGED'), ticket('D', 'REJECTED')]
        actions, esc = self.plan(tickets, publish=True, can_repair=True)
        self.assertEqual((actions, esc), ([], {}))
        needs = {i['ticket']: i['need'] for i in inbox(tickets, esc)}
        self.assertEqual(needs, {'A': 'human risk review', 'B': 'review and merge draft PR'})


class AutopilotIntegration(unittest.TestCase):
    setUp = test_factory.FactoryTests.setUp
    tearDown = test_factory.FactoryTests.tearDown
    git = test_factory.FactoryTests.git
    commit = test_factory.FactoryTests.commit
    cli = test_factory.FactoryTests.cli
    add = test_factory.FactoryTests.add
    states = test_factory.FactoryTests.states
    configure = test_assurance.AssuranceTests.configure

    def pilot(self, *args, code=0):
        p = self.cli('autopilot', *args, code=code)
        events = [json.loads(line) for line in p.stdout.splitlines() if line.startswith('{')]
        self.assertEqual(events[-1]['event'], 'stop')
        return events

    def builds(self):
        return len(list(self.events.glob('*builder*.json')))

    def test_preview_changes_nothing(self):
        self.add('A')
        events = self.pilot()
        self.assertEqual(events[0]['actions'], ['run A'])
        self.assertEqual(self.states()['A']['state'], 'PENDING')
        self.assertEqual(self.builds(), 0)

    def test_runs_until_only_a_merge_is_needed_then_continues(self):
        self.add('A'); self.add('B', depends=['A'])
        stop = self.pilot('--execute')[-1]
        self.assertTrue(stop['reason'].startswith('quiescent'), stop)
        self.assertEqual(stop['states'], {'A': 'READY', 'B': 'PENDING'})
        needs = {i['ticket']: i['need'] for i in stop['inbox']}
        self.assertEqual(needs, {'A': 'publish or merge', 'B': 'nothing yet (waiting)'})
        # The only human act: merge A. The next autopilot pass finishes B unaided.
        self.git('merge', '--ff-only', '-q', self.states()['A']['head_sha'])
        stop = self.pilot('--execute')[-1]
        self.assertEqual(stop['states'], {'A': 'MERGED', 'B': 'READY'})

    def test_final_merge_with_nothing_waiting_is_recorded(self):
        self.add('A')
        self.pilot('--execute')
        self.assertEqual(self.states()['A']['state'], 'READY')
        self.git('merge', '--ff-only', '-q', self.states()['A']['head_sha'])
        self.pilot()
        self.assertEqual(self.states()['A']['state'], 'READY')  # a preview writes nothing
        events = self.pilot('--execute', '--publish')
        stop = events[-1]
        self.assertTrue(stop['reason'].startswith('quiescent'), stop)
        self.assertEqual(stop['states'], {'A': 'MERGED'})
        self.assertNotIn('A', [i.get('ticket') for i in stop['inbox']])
        planned = [a for e in events if e['event'] == 'plan' for a in e['actions']]
        self.assertNotIn('publish A', planned)
        steps = [e for e in events if e['event'] == 'step' and e['action'] == 'reconcile']
        self.assertEqual(steps[0]['returncode'], 0)
        self.assertLess(events.index(steps[0]), next(i for i, e in enumerate(events) if e['event'] == 'plan'))

    def test_inbox_after_sibling_merge_asks_for_rebuild(self):
        self.add('A'); self.add('B')
        stop = self.pilot('--execute')[-1]
        self.assertEqual(stop['states'], {'A': 'READY', 'B': 'READY'})
        self.git('merge', '--no-ff', '-q', '-m', 'merge A', self.states()['A']['head_sha'])
        old = self.states()['B']
        self.assertFalse(old['verification_current'])
        self.assertTrue(old['verification_error'].startswith('Base changed'), old['verification_error'])
        listed = {i['ticket']: i for i in json.loads(self.cli('inbox').stdout)['inbox']}
        self.assertEqual(listed['A']['need'], 'record merge')  # not yet reconciled: never "rebuild A"
        self.assertTrue(listed['B']['need'].startswith('rebuild'), listed['B'])
        preview = self.pilot('--publish')[0]['actions']
        self.assertNotIn('publish B', preview)
        self.assertNotIn('refresh A', preview)
        events = self.pilot('--execute', '--publish')
        stop = events[-1]
        self.assertTrue(stop['reason'].startswith('quiescent'), stop)
        self.assertEqual(stop['states'], {'A': 'MERGED', 'B': 'READY'})
        row = self.states()['B']
        self.assertTrue(row['verification_current'], row['verification_error'])
        self.assertEqual(row['base_sha'], self.git('rev-parse', 'HEAD'))
        self.assertNotEqual(row['head_sha'], old['head_sha'])
        self.assertEqual(row['attempts'], old['attempts'])  # a refresh spends no attempt
        steps = [(e['action'], e['ticket']) for e in events if e['event'] == 'step']
        self.assertLess(steps.index(('refresh', 'B')), steps.index(('run', 'B')))
        if ('publish', 'B') in steps:  # only the rebuilt, current candidate may be published
            self.assertLess(steps.index(('run', 'B')), steps.index(('publish', 'B')))
        ledger = json.loads(self.cli('events', '--limit', '500').stdout)
        self.assertFalse(ledger['has_more'])
        b_events = [e for e in ledger['events'] if e['ticket'] == 'B']
        self.assertNotIn('BLOCKED', [e['state'] for e in b_events])
        refresh = [e for e in b_events if e['action'] == 'refresh']
        self.assertEqual([(e['state'], e['reason']) for e in refresh], [('PENDING', old['verification_error'])])
        self.cli('ledger-verify')

    def test_stale_rebuild_on_the_same_base_escalates(self):
        self.add('B')
        self.pilot('--execute')
        dirty = lambda: (Path(self.states()['B']['worktree']) / 'stray.txt').write_text('x', encoding='utf-8')
        dirty()  # the base does not move: only the retained worktree changed
        row = self.states()['B']
        self.assertTrue(row['verification_error'].startswith('Candidate changed'), row['verification_error'])
        events = self.pilot('--execute')
        steps = [(e['action'], e['ticket']) for e in events if e['event'] == 'step']
        self.assertIn(('refresh', 'B'), steps)
        row = self.states()['B']
        self.assertEqual((row['state'], row['attempts']), ('READY', 2))  # base unchanged: the rebuild counts
        self.assertTrue(row['verification_current'])
        dirty()  # stale again, deterministically, on the same base
        events = self.pilot('--execute')
        steps = [(e['action'], e['ticket']) for e in events if e['event'] == 'step']
        self.assertNotIn(('refresh', 'B'), steps)
        stop = events[-1]
        self.assertEqual(self.states()['B']['attempts'], 2)
        item = next(i for i in stop['inbox'] if i.get('ticket') == 'B')
        self.assertEqual(item['need'], 'diagnose')
        self.assertIn('stale again', item['detail'])

    def test_local_config_edit_is_not_called_stale(self):
        import control_plane_api as api
        from runtime import CONFIG_GATE, locations
        self.add('B')
        self.pilot('--execute')
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        c['timeout_seconds'] = 11
        self.cfg.write_text(json.dumps(c), encoding='utf-8')  # edited, not committed
        row = self.states()['B']
        self.assertFalse(row['verification_current'])
        self.assertTrue(row['verification_error'].startswith(CONFIG_GATE[1]), row['verification_error'])
        plan = self.pilot('--publish')[0]['actions']
        self.assertNotIn('refresh B', plan)
        self.assertNotIn('publish B', plan)
        listed = {i['ticket']: i for i in json.loads(self.cli('inbox').stdout)['inbox']}
        self.assertFalse(listed['B']['need'].startswith('rebuild'), listed['B'])
        home = locations(self.repo)[1]
        self.assertNotIn('refresh', api.ticket_detail(home, self.repo, 'B')['commands'])
        need = {i['ticket']: i['need'] for i in api.queue(home, self.repo)['items']}['B']
        self.assertFalse(need.startswith('rebuild'), need)

    def test_reconcile_refusal_stops_the_round(self):
        self.add('A')
        (self.repo / 'dirty').write_text('x', encoding='utf-8')
        stop = self.pilot('--execute', code=3)[-1]
        self.assertIn('reconcile refused', stop['reason'])
        self.assertEqual(self.builds(), 0)

    def test_failure_loop_escalates_after_one_automatic_retry(self):
        self.add('A', title='REJECT')
        stop = self.pilot('--execute')[-1]
        row = self.states()['A']
        self.assertEqual((row['state'], row['attempts']), ('BLOCKED', 2))
        self.assertIn('failure loop', stop['inbox'][0]['detail'])
        # Memory persists: a second autopilot does not spend another attempt.
        self.pilot('--execute')
        self.assertEqual(self.states()['A']['attempts'], 2)
        listed = json.loads(self.cli('inbox').stdout)['inbox']
        self.assertEqual(listed[0]['need'], 'diagnose')

    def test_agent_step_budget_stops_before_spending(self):
        self.add('A', title='REJECT')
        stop = self.pilot('--execute', '--max-steps', '1', code=3)[-1]
        self.assertIn('agent-step budget', stop['reason'])
        self.assertEqual(self.states()['A']['attempts'], 1)

    def test_review_findings_are_repaired_without_a_person(self):
        self.configure(risk=False); self.add('B', title='REPAIR')
        events = self.pilot('--execute')
        self.assertIn('repair', [e.get('action') for e in events])
        row = self.states()['B']
        self.assertEqual((row['state'], row['attempts']), ('READY', 2))
        stop = self.pilot('--execute', '--publish')[-1]
        self.assertIsNone(self.states()['B']['pr_url'])
        self.assertEqual(stop['inbox'][0]['need'], 'review repaired candidate, then publish')

    def test_repair_that_does_not_help_escalates(self):
        self.configure(risk=False); self.add('B', title='REPAIR ALWAYS')
        stop = self.pilot('--execute')[-1]
        row = self.states()['B']
        self.assertEqual((row['state'], row['attempts']), ('BLOCKED', 2))
        self.assertIn('repair loop', stop['inbox'][0]['detail'])

    def test_risk_gate_still_waits_for_a_human(self):
        self.configure(); self.add('A', title='REPAIR')
        stop = self.pilot('--execute', '--publish')[-1]
        self.assertEqual(self.states()['A']['state'], 'AWAITING_HUMAN')
        self.assertEqual(stop['inbox'][0]['need'], 'human risk review')

    def test_held_ticket_is_left_alone(self):
        self.add('A'); self.cli('hold', '--ticket', 'A', '--hold-version', '0', '--reason', 'owner paused')
        stop = self.pilot('--execute')[-1]
        self.assertEqual(self.states()['A']['state'], 'PENDING')
        self.assertEqual(self.builds(), 0)
        self.assertEqual(stop['inbox'][0]['need'], 'release hold')


if __name__ == '__main__':
    unittest.main()
