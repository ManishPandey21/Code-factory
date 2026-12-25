"""Scripted stand-in for builder and reviewer agents. Never presented as an AI model run.

Used by ``scripts/sample_app_pilot.py --agents scripted`` to prove the sample app's
tickets, trusted runner, acceptance tests and negative controls work end to end
without a signed-in agent CLI. The builder writes a known-good reference solution
(or, with SAMPLE_APP_WEAK_TESTS=1, one whose tests miss validation, which must be blocked);
the reviewer passes, citing the tests the controller actually observed.

It runs through the bridge's scripted provider (providers/scripted.py), which records every
run as scripted, with no model and no token usage:

    agent_bridge.py --provider scripted --script scripted_agent.py --mode builder|reviewer ...

The provider runs ``python scripted_agent.py MODE`` with the prompt on stdin and reads the
final answer from stdout.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

SOLUTION = {
    'TIP-001': {
        'tipcalc/__init__.py': '"""Tip calculator: split a bill and its tip evenly."""\n'
                               'from tipcalc.core import split_bill\n\n__all__ = [\'split_bill\']\n',
        'tipcalc/core.py': '''"""Split a bill plus tip evenly, in exact decimal money."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

CENT = Decimal('0.01')


def _amount(value, name):
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise ValueError('%s must be a number, got %r' % (name, value)) from None
    if not amount.is_finite():
        raise ValueError('%s must be finite' % name)
    if amount < 0:
        raise ValueError('%s must not be negative' % name)
    return amount


def split_bill(total, tip_percent, people):
    """Return what each of `people` pays for `total` plus a `tip_percent` tip, rounded to cents."""
    if isinstance(people, bool) or not isinstance(people, int) or people < 1:
        raise ValueError('people must be a positive integer')
    bill = _amount(total, 'total')
    tip = _amount(tip_percent, 'tip_percent')
    share = bill * (1 + tip / 100) / people
    return share.quantize(CENT, rounding=ROUND_HALF_UP)
''',
        'tests/test_core.py': '''import unittest
from decimal import Decimal

from tipcalc.core import split_bill


class SplitBillTest(unittest.TestCase):
    def test_tip_is_added_before_splitting(self):
        self.assertEqual(split_bill('100', '15', 4), Decimal('28.75'))
        self.assertEqual(split_bill(60, 20, 3), Decimal('24.00'))

    def test_rounds_half_up_to_cents(self):
        self.assertEqual(split_bill('10', '0', 3), Decimal('3.33'))
        self.assertEqual(split_bill('0.05', '0', 2), Decimal('0.03'))

    def test_rejects_invalid_input(self):
        for args in (('100', '15', 0), ('-1', '15', 2), ('100', '-5', 2), ('abc', '15', 2)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                split_bill(*args)


if __name__ == '__main__':
    unittest.main()
''',
    },
    'TIP-002': {
        'tipcalc/cli.py': '''"""Command line: python -m tipcalc TOTAL TIP_PERCENT PEOPLE."""
import sys

from tipcalc.core import split_bill

USAGE = 'usage: python -m tipcalc TOTAL TIP_PERCENT PEOPLE'


def main(argv):
    if len(argv) != 3:
        print(USAGE, file=sys.stderr)
        return 2
    total, tip, people = argv
    try:
        share = split_bill(total, tip, int(people))
    except ValueError as exc:
        print('error: %s' % exc, file=sys.stderr)
        return 2
    print('Each person pays %s' % share)
    return 0
''',
        'tipcalc/__main__.py': 'import sys\n\nfrom tipcalc.cli import main\n\nsys.exit(main(sys.argv[1:]))\n',
        'tests/test_cli.py': '''import io
import unittest
from contextlib import redirect_stderr, redirect_stdout

from tipcalc.cli import main


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CliTest(unittest.TestCase):
    def test_prints_each_share(self):
        self.assertEqual(run('100', '15', '4'), (0, 'Each person pays 28.75\\n', ''))
        self.assertEqual(run('60', '20', '3')[1], 'Each person pays 24.00\\n')

    def test_invalid_input_exits_2(self):
        for argv in (('100', '15', '0'), ('100', '15'), ('x', '15', '2'), ('100', '15', 'two')):
            with self.subTest(argv=argv):
                code, out, err = run(*argv)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.strip())


if __name__ == '__main__':
    unittest.main()
''',
    },
}


def ticket_from(prompt):
    return json.JSONDecoder().raw_decode(prompt[prompt.index('{'):])[0]


def _data_block(label, prompt):
    # The factory fences agent inputs as <<DATA LABEL nonce>> ... <<END LABEL nonce>>.
    match = re.search(r'^<<DATA ' + label + r' ([0-9a-f]{16})>>\n(.*?)\n<<END ' + label + r' \1>>$',
                      prompt, re.M | re.S)
    if match is None:
        raise ValueError('no ' + label + ' data block in the prompt')
    return match.group(2)


def main(argv):
    mode = argv[0]
    prompt = sys.stdin.read()
    ticket = ticket_from(prompt)
    if mode == 'builder':
        files = dict(SOLUTION[ticket['id']])
        if os.environ.get('SAMPLE_APP_WEAK_TESTS') and 'tests/test_core.py' in files:
            # A builder whose tests skip validation: the no-validation control must block it.
            text = files['tests/test_core.py']
            start = text.index('    def test_rejects_invalid_input')
            files['tests/test_core.py'] = text[:start] + text[text.index('\n\nif __name__'):]
        for path, text in files.items():
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(text, encoding='utf-8')
        print('Scripted fixture wrote the reference solution for ' + ticket['id'])
        return 0
    git = lambda *a: subprocess.check_output(['git', *a], text=True, encoding='utf-8').strip()
    evidence = json.loads(_data_block('COLD_TEST_EVIDENCE', prompt))
    check = evidence['checks'][0]
    test_file = 'tests/test_core.py' if ticket['id'] == 'TIP-001' else 'tests/test_cli.py'
    wanted = json.dumps(['tipcalc', 'repo', test_file], separators=(',', ':'))
    ids = [t['id'] for t in check['counts']['tests']]
    test = wanted if wanted in ids else ids[0]
    result = {'verdict': 'PASS', 'reviewed_head': git('rev-parse', 'HEAD'), 'base': git('rev-parse', 'HEAD^'),
              'findings': [], 'evidence_digest': evidence['digest'], 'tests_confirmed': True,
              'covered_files': evidence['files'],
              'acceptance_covered': list(range(len(evidence['acceptance']))),
              'acceptance_tests': [{'acceptance': i, 'tests': [{'check': check['id'], 'test': test}]}
                                   for i in range(len(evidence['acceptance']))]}
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
