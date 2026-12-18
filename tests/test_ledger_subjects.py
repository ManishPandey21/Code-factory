import json
from pathlib import Path
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import control_plane_api as api
import ledger_view
import records
import test_approval_policy
import test_assurance
import test_control_plane_api
import test_factory


class LedgerSubjects(unittest.TestCase):
    setUp = test_factory.FactoryTests.setUp
    tearDown = test_factory.FactoryTests.tearDown
    git = test_factory.FactoryTests.git
    commit = test_factory.FactoryTests.commit
    cli = test_factory.FactoryTests.cli
    add = test_factory.FactoryTests.add
    states = test_factory.FactoryTests.states
    configure = test_assurance.AssuranceTests.configure
    configure_policy = test_approval_policy.PolicyIntegration.configure_policy
    build = test_control_plane_api.ControlPlaneApi.build

    def goal_event(self):
        with records.connect(self.home_dir) as con:
            records.record(con, records.subject('goal', 'G'), 'OPEN', {'action': 'goal_open'})

    def test_helpers(self):
        self.assertEqual(records.subject('proposal', 'P1'), 'proposal:P1')
        self.assertTrue(records.is_ticket_subject('T-1'))
        self.assertFalse(records.is_ticket_subject('goal:G'))
        with self.assertRaises(ValueError):
            records.subject('ticket', 'x')

    def test_goal_events_do_not_count_as_tickets(self):
        self.build()
        now = time.time()
        before = api.floor(self.home_dir, self.repo, now=now, window=3600)
        audit_before = api.audit(self.home_dir, self.repo)
        self.goal_event()
        after = api.floor(self.home_dir, self.repo, now=now, window=3600)
        self.assertEqual(before['throughput'], after['throughput'])
        self.assertEqual(before['series'], after['series'])
        self.assertEqual(before['recent'], after['recent'])
        audit = api.audit(self.home_dir, self.repo)
        self.assertNotIn('goal:G', [e['ticket'] for e in audit['events']])
        self.assertEqual((audit['total'], audit['matched']), (audit_before['total'], audit_before['matched']))
        self.assertNotIn('goal:G', audit['facets']['ticket'])
        self.assertTrue(audit['integrity']['checks'])
        snap = ledger_view.snapshot(self.home_dir, repo=self.repo)
        self.assertNotIn('goal:G', [e['ticket'] for e in snap['events']])

    def test_audit_can_ask_for_goal_events(self):
        self.build()
        self.goal_event()
        found = api.audit(self.home_dir, self.repo, ticket='goal:G')
        self.assertEqual([(e['ticket'], e['state']) for e in found['events']], [('goal:G', 'OPEN')])

    def test_chain_verifies_with_prefixed_subjects(self):
        self.build()
        self.goal_event()
        out = self.cli('ledger-verify')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)


if __name__ == '__main__':
    unittest.main()
