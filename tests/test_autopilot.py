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

    def review_ticket(self, finding):
        review = {'verdict': 'CHANGES_REQUIRED', 'lenses': {'spec': {'verdict': 'CHANGES_REQUIRED', 'findings': [finding]}}}
        return ticket('A', 'BLOCKED', error='review', head_sha='c' * 40, review_json=review,
                      ticket={'role': 'backend'})

    def test_review_findings_are_never_repaired_or_retried_by_the_planner(self):
        auto = {'categories': ['lint', 'imports']}
        cases = {'judgement finding': ('missing test', dict(can_repair=True, auto_policy=auto), 'need a person'),
                 'no auto policy': ('unused import os', dict(can_repair=True), 'need a person'),
                 'no repair policy': ('unused import os', dict(can_repair=False, auto_policy=auto), 'retry --ticket A'),
                 'routine, still blocked': ('unused import os', dict(can_repair=True, auto_policy=auto),
                                            'remained after automatic repair')}
        for name, (finding, opts, expected) in cases.items():
            with self.subTest(case=name):
                actions, esc = self.plan([self.review_ticket(finding)], **opts)
                self.assertEqual(actions, [])
                self.assertIn(expected, esc['A'])
        _, esc = self.plan([self.review_ticket('missing test')], can_repair=True, auto_policy=auto)
        self.assertIn('repair --ticket A --head ' + 'c' * 40, esc['A'])

    def test_publish_is_opt_in_and_precedes_agent_work(self):
        tickets = [ticket('A', 'BLOCKED', error='e'), ticket('B', 'READY', head_sha='d' * 40)]
        self.assertEqual([a['action'] for a in self.plan(tickets)[0]], ['retry'])
        self.assertEqual([a['action'] for a in self.plan(tickets, publish=True)[0]], ['publish', 'retry'])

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

    def test_routine_findings_are_repaired_without_a_person(self):
        self.configure(risk=False, auto=True); self.add('B', title='REPAIR LINT')
        events = self.pilot('--execute')
        # The run step repaired it; the planner itself never starts a repair.
        self.assertNotIn('repair', [e.get('action') for e in events])
        row = self.states()['B']
        self.assertEqual((row['state'], row['attempts']), ('READY', 2))
        stop = self.pilot('--execute', '--publish')[-1]
        self.assertIsNone(self.states()['B']['pr_url'])
        self.assertEqual(stop['inbox'][0]['need'], 'review repaired candidate, then publish')

    def test_non_routine_findings_go_to_the_inbox(self):
        for title in ('REPAIR', 'REPAIR HUMAN'):
            with self.subTest(title=title):
                self.tearDown(); self.setUp()
                self.configure(risk=False, auto=True); self.add('B', title=title)
                stop = self.pilot('--execute')[-1]
                row = self.states()['B']
                self.assertEqual((row['state'], row['attempts']), ('BLOCKED', 1))
                self.assertEqual(stop['inbox'][0]['need'], 'diagnose')
                self.assertIn('need a person', stop['inbox'][0]['detail'])

    def test_repair_that_does_not_help_escalates(self):
        self.configure(risk=False, auto=True); self.add('B', title='REPAIR ALWAYS LINT')
        stop = self.pilot('--execute')[-1]
        row = self.states()['B']
        self.assertEqual((row['state'], row['attempts']), ('BLOCKED', 2))
        self.assertIn('remained after automatic repair', stop['inbox'][0]['detail'])

    def test_risk_gate_still_waits_for_a_human(self):
        self.configure(); self.add('A')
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
