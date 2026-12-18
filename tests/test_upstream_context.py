"""Upstream context: what a dependent builder is told about its merged dependencies."""
import json
from pathlib import Path
import sqlite3
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
import instructions  # noqa: E402
from runtime import locations  # noqa: E402
import test_assurance  # noqa: E402
import test_negative_control  # noqa: E402
import test_factory  # noqa: E402


class UpstreamContext(unittest.TestCase):
    setUp = test_factory.FactoryTests.setUp
    tearDown = test_factory.FactoryTests.tearDown
    git = test_factory.FactoryTests.git
    commit = test_factory.FactoryTests.commit
    cli = test_factory.FactoryTests.cli
    add = test_factory.FactoryTests.add
    states = test_factory.FactoryTests.states
    configure = test_assurance.AssuranceTests.configure

    configure_probe = test_negative_control.NegativeControlTests.configure_probe

    def test_dependent_builder_sees_upstream_handoff_files_and_tests(self):
        (self.repo / 'A.py').write_text('value = 42  # base\n', encoding='utf-8')
        self.configure_probe(paths=['A.py', 'test_added.py'], title='Implement HANDOFF EXTRA_TEST fixture')
        self.cli('run', '--execute')
        self.assertEqual(self.states()['A']['state'], 'READY')
        self.git('merge', '--ff-only', self.states()['A']['head_sha'])
        self.add('B', depends=['A'])
        self.cli('run', '--execute', code=1)  # the probe check blocks B, but only after its prompt is written
        self.assertEqual(self.states()['A']['state'], 'MERGED')
        home = locations(self.repo)[1]
        prompt = next((home / 'logs').glob('B-*/builder-prompt.txt')).read_text(encoding='utf-8')
        self.assertTrue(prompt.lstrip().find('{') < prompt.find('<<DATA UPSTREAM'))
        self.assertIn('<<DATA UPSTREAM', prompt)
        self.assertIn('fixture handoff summary', prompt)
        self.assertIn('M A.py', prompt)
        self.assertIn('A test_added.py', prompt)

    def test_upstream_without_evidence_does_not_fail(self):
        home = locations(self.repo)[1]
        with sqlite3.connect(home / 'ledger.sqlite3') as con:
            con.execute('INSERT INTO tickets (id, ticket, state, updated) VALUES (?, ?, ?, 0)',
                        ('OLD', json.dumps({'id': 'OLD', 'title': 'Old work'}), 'MERGED'))
        text = instructions.upstream_context(home, self.repo, {'depends_on': ['OLD', 'GONE']})
        self.assertIn('<<DATA UPSTREAM', text)
        self.assertIn('id: OLD', text)
        self.assertIn('no recorded candidate', text)
        self.assertIn('id: GONE', text)
        self.assertEqual(instructions.upstream_context(home, self.repo, {'depends_on': []}), '')

    def test_upstream_is_capped(self):
        home = locations(self.repo)[1]
        handoff = {'schema': 1, 'summary': 's', 'interfaces': [], 'caveats': [('%02d' % i) * 150 for i in range(20)]}
        ids = ['D%d' % n for n in range(5)]
        with sqlite3.connect(home / 'ledger.sqlite3') as con:
            for d in ids:
                con.execute('INSERT INTO tickets (id, ticket, state, handoff_json, updated) VALUES (?, ?, ?, ?, 0)',
                            (d, json.dumps({'id': d, 'title': d}), 'MERGED', json.dumps(handoff)))
        text = instructions.upstream_context(home, self.repo, {'depends_on': ids})
        self.assertLessEqual(len(text.encode('utf-8')), 12 * 1024)
        self.assertTrue(text.endswith('[truncated]'))

    def test_candidate_tests_keeps_passing_tests_of_added_files(self):
        import knowledge
        report = self.home / 'report.json'
        tests = [{'id': 'test_added.py::test_new', 'status': 'passed'}, {'id': 'test_old.py::test_x', 'status': 'passed'},
                 {'id': 'test_added.py::test_new', 'status': 'passed'}][:2]
        report.write_text(json.dumps({'status': 'passed', 'total': 2, 'passed': 2, 'failed': 0, 'skipped': 0,
                                      'tests': tests}), encoding='utf-8')
        lens = {'evidence': {'checks': [{'report': str(report)}, {'report': str(self.home / 'missing.json')}]}}
        review = {'lenses': {'spec': lens, 'standards': lens}}
        self.assertEqual(knowledge.candidate_tests(review, {'test_added.py'}), ['test_added.py::test_new'])
        self.assertEqual(knowledge.candidate_tests(None, {'test_added.py'}), [])

    def test_candidate_tests_matches_probe_format_ids(self):
        import knowledge
        ids = ['["pytest","tests.api.test_x","test_a"]', '["pytest","tests.api.test_x.Cls","test_b"]',
               '["pytest","tests.api.test_other","test_c"]', '["pytest","tests.api.test_xy","test_d"]',
               '["pytest"]', '[not json', '{"a": 1}']
        report = self.home / 'report2.json'
        report.write_text(json.dumps({'status': 'passed', 'total': len(ids), 'passed': len(ids), 'failed': 0, 'skipped': 0,
                                      'tests': [{'id': i, 'status': 'passed'} for i in ids]}), encoding='utf-8')
        review = {'lenses': {'spec': {'evidence': {'checks': [{'report': str(report)}]}}}}
        self.assertEqual(knowledge.candidate_tests(review, {'tests/api/test_x.py'}), sorted(ids[:2]))


if __name__ == '__main__':
    unittest.main()
