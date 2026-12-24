import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import approval_policy
import review_policy
from runtime import protected
import test_assurance
import test_factory

POLICY = {'author': 'Owner Name', 'max_level': 'medium', 'exclude_paths': [], 'note': 'Routine medium changes'}
RISK_CFG = {'risk': {'minimum_level': 'low', 'human_review_levels': ['medium', 'high', 'critical'], 'path_levels': []}}


def decide(risk, files=('src/b.py',), ticket=None, repaired=False, policy=POLICY):
    return approval_policy.decide(policy, risk, list(files), ticket or {'role': 'backend'}, repaired,
                                  protected, review_policy.matches)


class DecisionTests(unittest.TestCase):
    medium = {'level': 'medium', 'requires_human': True, 'assessment': {'requires_human': False}}

    def test_validation_refuses_high_or_missing_risk_gate_or_owner(self):
        approval_policy.validate(POLICY, RISK_CFG)
        for bad, cfg in ((dict(POLICY, max_level='high'), RISK_CFG), (dict(POLICY, max_level='critical'), RISK_CFG),
                         (dict(POLICY, author=' '), RISK_CFG), (POLICY, {}),
                         ({k: v for k, v in POLICY.items() if k != 'note'}, RISK_CFG),
                         (dict(POLICY, extra=1), RISK_CFG)):
            with self.assertRaises(ValueError):
                approval_policy.validate(bad, cfg)

    def test_within_policy_is_approved(self):
        self.assertEqual(decide(self.medium), [])

    def test_every_exclusion_is_reported(self):
        risk = {'level': 'high', 'requires_human': True, 'assessment': {'requires_human': True}}
        reasons = decide(risk, files=['.github/workflows/x.yml', 'auth/login.py'], ticket={'role': 'critical'},
                         repaired=True, policy=dict(POLICY, exclude_paths=['auth/*']))
        text = ' | '.join(reasons)
        for expected in ('exceeds policy maximum', 'explicitly asked', 'critical-role', 'repair',
                         'protected paths', 'excluded by the policy'):
            self.assertIn(expected, text)

    def test_no_policy_or_no_gate_means_no_approval(self):
        self.assertTrue(decide(self.medium, policy=None))
        self.assertTrue(decide({'level': 'low', 'requires_human': False}))


class PolicyIntegration(unittest.TestCase):
    setUp = test_factory.FactoryTests.setUp
    tearDown = test_factory.FactoryTests.tearDown
    git = test_factory.FactoryTests.git
    commit = test_factory.FactoryTests.commit
    cli = test_factory.FactoryTests.cli
    add = test_factory.FactoryTests.add
    states = test_factory.FactoryTests.states
    configure = test_assurance.AssuranceTests.configure

    def configure_policy(self, **overrides):
        self.configure()
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        risk = c['review_policy']['risk']
        risk['human_review_levels'] = ['medium', 'high', 'critical']
        risk['path_levels'].append({'paths': ['B.py'], 'level': 'medium'})
        c['approval_policy'] = dict(POLICY, **overrides)
        self.cfg.write_text(json.dumps(c), encoding='utf-8'); self.commit()

    def pilot(self, *args):
        p = self.cli('autopilot', '--execute', *args)
        return [json.loads(x) for x in p.stdout.splitlines() if x.startswith('{')][-1]

    def test_medium_candidate_is_approved_by_policy_and_recorded(self):
        self.configure_policy(); self.add('B')
        stop = self.pilot()
        row = self.states()['B']
        self.assertEqual(row['state'], 'READY')
        self.assertTrue(row['verification_current'])
        approval = row['review_json']['human_approval']
        self.assertEqual(approval['decided_by'], 'policy')
        self.assertIn('Owner Name', approval['reviewer'])
        self.assertEqual(stop['inbox'][0]['need'], 'publish or merge')

    def test_high_risk_waits_for_a_person_with_the_reason(self):
        self.configure_policy(); self.add('A')
        stop = self.pilot()
        self.assertEqual(self.states()['A']['state'], 'AWAITING_HUMAN')
        self.assertEqual(stop['inbox'][0]['need'], 'human risk review')
        self.assertIn('exceeds policy maximum', stop['inbox'][0]['detail'])

    def test_assessor_request_and_policy_exclusion_beat_the_policy(self):
        self.configure_policy(exclude_paths=['C.py']); self.add('B', title='ASK_HUMAN'); self.add('C', paths=['C.py'])
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        c['review_policy']['risk']['path_levels'].append({'paths': ['C.py'], 'level': 'medium'})
        self.cfg.write_text(json.dumps(c), encoding='utf-8'); self.commit()
        stop = self.pilot()
        details = {i['ticket']: i['detail'] for i in stop['inbox']}
        self.assertEqual({t: r['state'] for t, r in self.states().items()}, {'B': 'AWAITING_HUMAN', 'C': 'AWAITING_HUMAN'})
        self.assertIn('explicitly asked', details['B'])
        self.assertIn('excluded by the policy', details['C'])

    def test_repaired_candidate_is_left_for_a_person(self):
        self.configure_policy()
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        c['repair_policy']['auto'] = {'categories': ['lint', 'imports', 'test_naming', 'formatting']}
        self.cfg.write_text(json.dumps(c), encoding='utf-8'); self.commit()
        self.add('B', title='LINT REPAIR')
        stop = self.pilot()
        row = self.states()['B']
        self.assertEqual((row['state'], row['attempts']), ('AWAITING_HUMAN', 2))
        self.assertIn('repair', stop['inbox'][0]['detail'])

    def test_preview_decides_without_recording(self):
        self.configure_policy(); self.add('B')
        self.cli('run', '--execute')
        row = self.states()['B']
        args = ['--ticket', 'B', '--head', row['head_sha'], '--risk-digest', row['review_json']['risk']['digest']]
        decision = json.loads(self.cli('policy-approve', *args).stdout.splitlines()[0])
        self.assertTrue(decision['approve'])
        self.assertEqual(self.states()['B']['state'], 'AWAITING_HUMAN')
        self.cli('policy-approve', '--ticket', 'B', '--head', '0' * 40, '--risk-digest', 'x', '--execute', code=2)

    def uncommit_config(self):
        self.git('rm', '-q', '--cached', '.infra-factory/config.json'); self.git('commit', '-qm', 'drop config')
        self.assertEqual(self.git('ls-tree', 'HEAD', '.infra-factory/config.json'), '')
        self.assertIn('?? .infra-factory/config.json', self.git('status', '--porcelain', '--untracked-files=all'))

    def test_uncommitted_policy_is_refused(self):
        self.configure_policy(); self.add('B')
        self.cli('run', '--execute')
        row = self.states()['B']
        self.assertEqual(row['state'], 'AWAITING_HUMAN')
        self.uncommit_config()
        p = self.cli('autopilot', '--execute', code=2)
        self.assertIn('not committed', p.stderr)
        self.assertEqual(self.states()['B']['state'], 'AWAITING_HUMAN')
        journal = self.repo / '.git/infra-factory/autopilot/journal.jsonl'
        text = journal.read_text(encoding='utf-8') if journal.exists() else ''
        self.assertNotIn('"action": "policy-approve"', text)  # not even attempted on an uncommitted policy
        p = self.cli('policy-approve', '--ticket', 'B', '--head', row['head_sha'],
                     '--risk-digest', row['review_json']['risk']['digest'], '--execute', code=2)
        self.assertIn('not committed', p.stderr)
        self.assertEqual(self.states()['B']['state'], 'AWAITING_HUMAN')

    def test_uncommitted_config_refuses_approve_publish_and_repair(self):
        self.configure_policy(); self.add('B'); self.add('A')
        self.cli('run', '--execute')
        ready = self.states()['B']
        self.cli('policy-approve', '--ticket', 'B', '--head', ready['head_sha'],
                 '--risk-digest', ready['review_json']['risk']['digest'], '--execute')
        self.assertEqual(self.states()['B']['state'], 'READY')
        waiting = self.states()['A']
        self.assertEqual(waiting['state'], 'AWAITING_HUMAN')
        before = self.states()
        self.uncommit_config()
        p = self.cli('approve', '--ticket', 'A', '--head', waiting['head_sha'],
                     '--risk-digest', waiting['review_json']['risk']['digest'],
                     '--reviewer', 'Person', '--note', 'ok', code=2)
        self.assertIn('not committed', p.stderr)
        p = self.cli('publish', '--ticket', 'B', '--execute', code=2)
        self.assertIn('not committed', p.stderr)
        p = self.cli('repair', '--ticket', 'A', '--head', waiting['head_sha'], '--source', 'review', '--execute', code=2)
        self.assertIn('not committed', p.stderr)
        after = self.states()
        self.assertEqual(after['B']['state'], 'READY')  # a gate refusal never demotes a READY candidate
        self.assertIsNone(after['B']['error'])
        for tid in ('A', 'B'):
            self.assertEqual({k: after[tid][k] for k in ('state', 'head_sha', 'attempts', 'error')},
                             {k: before[tid][k] for k in ('state', 'head_sha', 'attempts', 'error')})

    def test_modified_committed_config_is_refused(self):
        self.configure_policy(); self.add('B')
        self.cli('run', '--execute')
        row = self.states()['B']
        c = json.loads(self.cfg.read_text(encoding='utf-8')); c['timeout_seconds'] = 11
        self.cfg.write_text(json.dumps(c), encoding='utf-8')
        p = self.cli('policy-approve', '--ticket', 'B', '--head', row['head_sha'],
                     '--risk-digest', row['review_json']['risk']['digest'], '--execute', code=2)
        self.assertRegex(p.stderr, 'dirty|differs from the committed')
        self.assertEqual(self.states()['B']['state'], 'AWAITING_HUMAN')

    def test_committed_policy_approves(self):
        self.configure_policy(); self.add('B')
        self.cli('run', '--execute')
        row = self.states()['B']
        self.cli('policy-approve', '--ticket', 'B', '--head', row['head_sha'],
                 '--risk-digest', row['review_json']['risk']['digest'], '--execute')
        row = self.states()['B']
        self.assertEqual(row['state'], 'READY')
        self.assertTrue(row['verification_current'])
        self.assertEqual(row['review_json']['human_approval']['decided_by'], 'policy')

    def test_unsafe_policy_config_is_refused(self):
        self.configure_policy(max_level='high')
        self.add('B', code=2)
        self.cli('autopilot', '--execute', code=2)


if __name__ == '__main__':
    unittest.main()
