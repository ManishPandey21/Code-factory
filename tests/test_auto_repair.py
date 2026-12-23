from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import repair

AUTO = {'categories': ['lint', 'imports', 'test_naming', 'formatting']}


def review_of(*findings, verdict='CHANGES_REQUIRED', lens='standards', **extra):
    return {'verdict': verdict,
            'lenses': {lens: {'verdict': 'CHANGES_REQUIRED', 'findings': list(findings)}}, **extra}


class AutoClassifierTests(unittest.TestCase):
    def decide(self, *findings, auto=AUTO, ticket=None, **review):
        return repair.classify(auto, review_of(*findings, **review), ticket or {'role': 'builder'})

    def assert_human(self, decision):
        self.assertIs(decision['auto'], False, decision)
        self.assertTrue(decision['reason'])
        self.assertEqual(decision['categories'], [])

    def test_routine_categories_are_automatic(self):
        for text, categories in (
                ('ruff F401: unused import os', ['imports']),
                ('flake8 E501 line too long (101 > 100)', ['lint']),
                ('trailing whitespace on line 3', ['formatting']),
                ('black would reformat app.py', ['formatting']),
                ('missing newline at end of file', ['formatting']),
                ('rename test to test_parses_header', ['test_naming'])):
            with self.subTest(text=text):
                decision = self.decide(text)
                self.assertIs(decision['auto'], True, decision)
                for category in categories:
                    self.assertIn(category, decision['categories'])

    def test_disabled_category_is_not_repaired(self):
        self.assert_human(self.decide('trailing whitespace on line 3', auto={'categories': ['lint']}))

    def test_behaviour_findings_with_routine_words_need_a_person(self):
        for text in ('date formatting drops the timezone', 'CSV rows are not imported',
                     'whitespace in user names is not trimmed', 'naming convention of the public API changed',
                     'the formatter output is wrong for negative numbers',
                     'the button text renders black on a black background'):
            with self.subTest(text=text):
                self.assert_human(self.decide(text))

    def test_reviewer_counterexamples_need_a_person(self):
        for text in ('YAML indentation changes which key is nested',
                     'the test name says it checks expiry but it never does',
                     'eslint no-eval was disabled so user input reaches eval()',
                     'API returns E404 instead of 200',
                     'ruff config ignores F821 so undefined names pass',
                     'D200 docstring says it returns a list but it returns None',
                     'the C100 sensor reading is dropped',
                     'isort moved the plugin import after registration so plugins never load',
                     'unused variable: is_admin check is computed but not enforced',
                     'indentation (expected 4 spaces) moves the return out of the loop',
                     'line too long; also logs the request body',
                     'trailing whitespace and the header is skipped',
                     'unused import os means deletions are not logged',
                     'rename test to hide that the parser is not covered',
                     'would reformat the config value from 0755 to 755',
                     'trailing whitespace corrupts',
                     'keep unused import os',
                     'line too long (drops rows)'):
            with self.subTest(text=text):
                self.assert_human(self.decide(text))

    def test_tool_names_and_codes_are_not_routine_on_their_own(self):
        for text in ('ruff', 'eslint no-undef in app.js', 'isort configuration', 'prettier config', 'E501', 'F401 in app.py',
                     'check the indentation', 'the test name is misleading'):
            with self.subTest(text=text):
                self.assert_human(self.decide(text))

    def test_mechanical_forms_are_automatic(self):
        for text in ('unsorted imports', 'eslint: unused variable x', 'indentation (expected 4 spaces)',
                     'inconsistent indentation', 'mixed tabs and spaces',
                     'test name does not follow the test_ convention'):
            with self.subTest(text=text):
                self.assertIs(self.decide(text)['auto'], True)

    def test_templated_forms_are_automatic(self):
        for finding in ('app.py:3: trailing whitespace.', 'src/a.py line 3: E501 line too long (101 > 100 chars)',
                        'src/a.py:3:80: flake8: E501: line too long', 'unused import `os.path` in src/a.py',
                        'rename the test testParse to test_parse',
                        {'file': 'a.py', 'line': 3, 'message': 'unused import os', 'severity': 'low'}):
            with self.subTest(finding=finding):
                decision = self.decide(finding)
                self.assertIs(decision['auto'], True, decision)

    def test_anything_outside_the_template_needs_a_person(self):
        for finding in ('ruff f401: unused import os', ['unused import os'], {'file': 'a.py'},
                        {'message': 'unused import os', 'detail': 'the audit trail is lost'},
                        {'message': 'unused import os', 'file': 'a.py so deletions are not logged'}):
            with self.subTest(finding=finding):
                decision = self.decide(finding)
                self.assert_human(decision)
                self.assertIn('not a recognised mechanical form', decision['reason'])

    def test_any_judgement_word_requires_human(self):
        for text in ('unused import; also SQL injection in query()',
                     'line too long; acceptance criterion 2 not met', 'ruff F401 unused import (auth module)'):
            with self.subTest(text=text):
                self.assert_human(self.decide(text))

    def test_one_human_finding_blocks_the_whole_review(self):
        self.assert_human(self.decide('unused import os', 'missing test for empty input'))

    def test_structural_conditions_require_human(self):
        routine = 'unused import os'
        inconclusive = review_of(routine)
        inconclusive['lenses']['spec'] = {'verdict': 'INCONCLUSIVE', 'findings': []}
        cases = {
            'not configured': lambda: self.decide(routine, auto=None),
            'critical ticket': lambda: self.decide(routine, ticket={'role': 'critical'}),
            'verdict PASS': lambda: self.decide(routine, verdict='PASS'),
            'inconclusive lens': lambda: repair.classify(AUTO, inconclusive, {'role': 'builder'}),
            'specialist lens': lambda: self.decide(routine, lens='security'),
            'high risk': lambda: self.decide(routine, risk={'level': 'high'}),
            'assessor asks': lambda: self.decide(routine, risk={'assessment': {'requires_human': True}}),
            'too many': lambda: self.decide(*[routine] * 21),
            'empty finding': lambda: self.decide(''),
            'long finding': lambda: self.decide((routine + ' ').ljust(1001, 'x')),
            'more parts than are read': lambda: self.decide([routine] * 50 + ['SQL injection']),
        }
        for name, case in cases.items():
            with self.subTest(name):
                self.assert_human(case())

    def test_project_review_level_alone_does_not_block(self):
        # Shape recorded by review_policy.assess: the top-level flag includes human_review_levels.
        risk = {'level': 'medium', 'requires_human': True, 'assessment': {'requires_human': False}}
        self.assertIs(self.decide('unused import os', risk=risk)['auto'], True)
        self.assertIs(self.decide('unused import os',
                                  risk={'level': 'medium', 'assessment': {'requires_human': False}})['auto'], True)

    def test_finding_text_tolerates_any_structure(self):
        text = repair.finding_text({'file': 'a.py', 'message': 'unused import os', 'line': 3})
        self.assertIn('unused import os', text)
        self.assertNotIn('3', text)
        self.assertEqual(repair.finding_text(['x', {'y': ['z']}]), 'x z')
        self.assertEqual(repair.finding_text(42), '')
        nested = 'deep'
        for _ in range(1000):
            nested = [nested]
        self.assertEqual(repair.finding_text(nested), 'deep')
        self.assertEqual(len(repair.finding_text(['a'] * 10000).split()), 50)

    def test_policy_validation(self):
        repair.validate_policy({'max_repairs': 2, 'auto': AUTO})
        for auto in (None, {}, {'categories': []}, {'categories': ['lint', 'lint']}, {'categories': ['style']},
                     {'categories': ['lint'], 'extra': 1}, {'categories': [['lint']]}):
            with self.subTest(auto=auto), self.assertRaises(ValueError):
                repair.validate_policy({'max_repairs': 2, 'auto': auto})


if __name__ == '__main__':
    unittest.main()
