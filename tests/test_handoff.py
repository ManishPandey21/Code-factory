"""Builder handoff: read, validate and strip .factory-handoff.json."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

import handoff  # noqa: E402
import test_assurance  # noqa: E402
import test_factory  # noqa: E402
from records import connect, validate_ticket  # noqa: E402
from runtime import FactoryError, locations  # noqa: E402

VALID = {'schema': 1, 'summary': 's', 'interfaces': ['f()'], 'caveats': []}


class ReadHandoff(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        self.path = self.work / handoff.HANDOFF_NAME

    def tearDown(self):
        self.tmp.cleanup()

    def test_absent_is_none(self):
        self.assertEqual(handoff.read_handoff(self.work), (None, None))

    def test_valid_roundtrip(self):
        self.path.write_text(json.dumps(VALID), encoding='utf-8')
        self.assertEqual(handoff.read_handoff(self.work), (VALID, None))
        self.assertFalse(os.path.lexists(self.path))

    def check_invalid(self, prepare):
        prepare()
        result, error = handoff.read_handoff(self.work)
        self.assertIsNone(result)
        self.assertTrue(error)
        self.assertFalse(os.path.lexists(self.path))

    def write(self, data):
        self.path.write_text(data if isinstance(data, str) else json.dumps(data), encoding='utf-8')

    def test_invalid_cases(self):
        cases = {
            'oversized': lambda: self.write(json.dumps(VALID) + ' ' * 8200),
            'schema': lambda: self.write(dict(VALID, schema=2)),
            'non-string interface': lambda: self.write(dict(VALID, interfaces=[1])),
            '21 interfaces': lambda: self.write(dict(VALID, interfaces=['x'] * 21)),
            'long caveat': lambda: self.write(dict(VALID, caveats=['c' * 301])),
            'not json': lambda: self.write('{nope'),
            'symlink': None,
            'directory': lambda: (self.path.mkdir(), (self.path / 'inner').write_text('x', encoding='utf-8')),
        }
        for name, prepare in cases.items():
            with self.subTest(name):
                if name == 'symlink':
                    (self.work / 'target').write_text(json.dumps(VALID), encoding='utf-8')
                    try:
                        self.path.symlink_to(self.work / 'target')
                    except OSError:
                        self.skipTest('symlinks unavailable')
                    result, error = handoff.read_handoff(self.work)
                    self.assertIsNone(result)
                    self.assertTrue(error)
                    self.assertFalse(os.path.lexists(self.path))
                    self.assertTrue((self.work / 'target').exists())  # never followed or removed
                else:
                    self.check_invalid(prepare)


class HandoffIntegration(unittest.TestCase):
    setUp = test_factory.FactoryTests.setUp
    tearDown = test_factory.FactoryTests.tearDown
    git = test_factory.FactoryTests.git
    commit = test_factory.FactoryTests.commit
    cli = test_factory.FactoryTests.cli
    add = test_factory.FactoryTests.add
    states = test_factory.FactoryTests.states
    configure = test_assurance.AssuranceTests.configure

    def run_ticket(self):
        self.configure()
        c = json.loads(self.cfg.read_text(encoding='utf-8'))
        c['commands']['backend']['argv'][1] = str(ROOT / 'tests/fake_agent.py')  # builder only; reviewers and risk stay
        self.cfg.write_text(json.dumps(c), encoding='utf-8'); self.commit()
        self.add('H', title='Implement HANDOFF fixture')
        self.cli('run', '--execute')
        return self.states()['H']

    def test_handoff_recorded_and_not_committed(self):
        row = self.run_ticket()
        self.assertIn(row['state'], ('READY', 'AWAITING_HUMAN'))
        with connect(locations(self.repo)[1]) as con:
            stored = con.execute("SELECT handoff_json FROM tickets WHERE id='H'").fetchone()[0]
            events = [json.loads(r[0]) for r in con.execute("SELECT details FROM events WHERE ticket_id='H'")]
        self.assertEqual(json.loads(stored)['summary'], 'fixture handoff summary')
        self.assertTrue(any(e.get('action') == 'handoff' for e in events))
        names = self.git('show', '--name-only', '--format=', row['branch']).splitlines()
        self.assertNotIn('.factory-handoff.json', names)
        self.assertIn('H.py', names)

    def test_reviewers_and_risk_do_not_see_handoff(self):
        self.run_ticket()
        home = locations(self.repo)[1]
        prompts = list((home / 'logs').glob('H-*/review-*-prompt.txt')) + list((home / 'logs').glob('H-*/risk-prompt.txt'))
        self.assertTrue(any(p.name.startswith('review-') for p in prompts))
        self.assertTrue(any(p.name == 'risk-prompt.txt' for p in prompts))
        for p in prompts:
            self.assertNotIn('fixture handoff summary', p.read_text(encoding='utf-8'))

    def test_ticket_cannot_declare_handoff_path(self):
        t = {'id': 'P', 'title': 't', 'description': 'd', 'acceptance': ['a'],
             'paths': ['.factory-handoff.json'], 'depends_on': [], 'role': 'backend'}
        with self.assertRaisesRegex(FactoryError, 'Protected path'):
            validate_ticket(t)


if __name__ == '__main__':
    unittest.main()
