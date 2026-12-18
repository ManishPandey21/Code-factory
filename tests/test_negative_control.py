"""End-to-end mutation checks using real unittest assertions and native JUnit."""
import json
from pathlib import Path
import sys
import unittest
import test_factory as fixtures

ROOT = Path(__file__).resolve().parents[1]
TEST_ID = '["behavior","Value","test_value"]'
RUNNER = '''import runpy, sys, unittest
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, ElementTree
class Value(unittest.TestCase):
    def test_value(self):
        self.assertEqual(runpy.run_path('A.py')['value'], 42)
class Added(unittest.TestCase):
    def test_added(self):
        self.assertEqual(runpy.run_path('A.py')['value'], 42)
classes = [Value] + ([Added] if Path('test_added.py').is_file() else [])
root = Element('testsuite', name='behavior', tests=str(len(classes)))
result = unittest.TestResult()
for cls in classes:
    outcome = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(cls))
    case = SubElement(root, 'testcase', classname=cls.__name__, name='test_' + cls.__name__.lower())
    for _, message in outcome.failures:
        SubElement(case, 'failure', type='AssertionError').text = message
    for _, message in outcome.errors:
        SubElement(case, 'error').text = message
    result.failures += outcome.failures; result.errors += outcome.errors
Path('.test-output').mkdir(exist_ok=True)
ElementTree(root).write('.test-output/native.xml')
sys.exit(not result.wasSuccessful())
'''


class NegativeControlTests(unittest.TestCase):
    # Share fixture setup without inheriting/discovering the whole existing suite.
    setUp = fixtures.FactoryTests.setUp
    tearDown = fixtures.FactoryTests.tearDown
    git = fixtures.FactoryTests.git
    commit = fixtures.FactoryTests.commit
    cli = fixtures.FactoryTests.cli
    add = fixtures.FactoryTests.add
    states = fixtures.FactoryTests.states

    def configure_probe(self, mutation="Path('A.py').write_text('value = 41\\n')", **ticket):
        runner = self.home / 'native_runner.py'; runner.write_text(RUNNER, encoding='utf-8')
        (self.repo / '.gitignore').write_text('.test-output/\n', encoding='utf-8')
        config = json.loads(self.cfg.read_text(encoding='utf-8'))
        # One genuine behavior probe is sufficient to exercise the transport;
        # other check categories retain their explicit orchestration fixtures.
        check = config['verification']['checks'][0]
        check['argv'] = [sys.executable, str(ROOT / 'test_report.py'), '--report', '{report}',
                         '--junit', '.test-output/native.xml', '--mode', '{test_mode}',
                         '--', sys.executable, str(runner)]
        check['negative_control'] = {'argv': [sys.executable, '-c', 'from pathlib import Path; ' + mutation],
                                     'expected_failures': [TEST_ID]}
        self.cfg.write_text(json.dumps(config), encoding='utf-8'); self.commit()
        self.add('A', **ticket)

    def test_real_assertion_fails_on_mutation_and_original_stays_green(self):
        self.configure_probe(); self.cli('run', '--execute')
        row = self.states()['A']; self.assertEqual(row['state'], 'READY')
        self.assertEqual((Path(row['worktree']) / 'A.py').read_text(encoding='utf-8'), 'value = 42\n')
        check = row['review_json']['lenses']['spec']['evidence']['checks'][0]
        self.assertEqual(check['counts']['tests'], [{'id': TEST_ID, 'status': 'passed'}])
        self.assertEqual(check['negative_control']['counts']['tests'], [{'id': TEST_ID, 'status': 'failed'}])
        self.cli('publish', '--ticket', 'A')
        Path(check['negative_control']['diff']).write_text('tampered', encoding='utf-8')
        self.assertFalse(self.states()['A']['verification_current'])
        self.cli('publish', '--ticket', 'A', code=2)

    def test_new_test_catching_the_mutation_is_extra_coverage(self):
        (self.repo / 'A.py').write_text('value = 42  # base\n', encoding='utf-8')
        self.configure_probe(paths=['A.py', 'test_added.py'], title='Implement EXTRA_TEST fixture')
        self.cli('run', '--execute')
        row = self.states()['A']; self.assertEqual(row['state'], 'READY', row['error'])
        check = row['review_json']['lenses']['spec']['evidence']['checks'][0]
        self.assertEqual(check['negative_control']['new_tests_caught'], ['["behavior","Added","test_added"]'])
        self.assertTrue(row['verification_current'])
        self.cli('publish', '--ticket', 'A')
        base_report = Path(check['negative_control']['base_report'])
        self.assertIn('base-reports', base_report.parts)
        base_report.write_text(base_report.read_text(encoding='utf-8').replace('test_value', 'test_other'), encoding='utf-8')
        self.assertFalse(self.states()['A']['verification_current'])
        self.cli('publish', '--ticket', 'A', code=2)

    def test_extra_failure_in_a_test_that_existed_on_base_blocks(self):
        (self.repo / 'A.py').write_text('value = 42  # base\n', encoding='utf-8')
        (self.repo / 'test_added.py').write_text('# already on base\n', encoding='utf-8')
        self.configure_probe()
        self.cli('run', '--execute', code=1)
        row = self.states()['A']; self.assertEqual(row['state'], 'BLOCKED')
        self.assertIn('already existed on base', row['error'])

    def test_extra_failures_block_when_the_base_inventory_cannot_be_run(self):
        self.configure_probe(paths=['A.py', 'test_added.py'], title='Implement EXTRA_TEST fixture')
        self.cli('run', '--execute', code=1)
        row = self.states()['A']; self.assertEqual(row['state'], 'BLOCKED')
        self.assertIn('base test inventory could not be established', row['error'])

    def test_surviving_mutation_blocks_before_review(self):
        self.configure_probe("Path('A.py').write_text('value = 42 # still works\\n')")
        self.cli('run', '--execute', code=1)
        self.assertEqual(self.states()['A']['state'], 'BLOCKED')
        self.assertFalse(list(self.events.glob('*reviewer*.json')))

    def test_crash_is_not_a_detected_defect(self):
        self.configure_probe("Path('A.py').write_text('raise RuntimeError(123)\\n')")
        self.cli('run', '--execute', code=1)
        self.assertEqual(self.states()['A']['state'], 'BLOCKED')

    def test_mutating_tests_is_rejected(self):
        self.configure_probe("Path('test_fake.py').write_text('assert False\\n')")
        self.cli('run', '--execute', code=1)
        self.assertIn('test or protected input', self.states()['A']['error'])

    def test_no_mutation_is_rejected(self):
        self.configure_probe('pass')
        self.cli('run', '--execute', code=1)
        self.assertIn('must modify production files', self.states()['A']['error'])


    def test_suffix_colliding_check_ids_retain_distinct_artifacts(self):
        config = json.loads(self.cfg.read_text(encoding='utf-8'))
        config['verification']['checks'][1]['id'] = config['verification']['checks'][0]['id'] + '-negative'
        self.cfg.write_text(json.dumps(config), encoding='utf-8'); self.commit(); self.add('A')
        self.cli('run', '--execute')
        evidence = self.states()['A']['review_json']['lenses']['spec']['evidence']
        reports = [check['report'] for check in evidence['checks']]
        negative_reports = [check['negative_control']['report'] for check in evidence['checks']]
        self.assertEqual(len(set(reports + negative_reports)), 2 * len(evidence['checks']))
        for check in evidence['checks']:
            directory = Path(check['report']).parent.parent
            self.assertIn(str(directory / 'positive.log'), evidence['artifacts'])
        self.cli('publish', '--ticket', 'A')
