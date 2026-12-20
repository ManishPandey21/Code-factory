"""Operator-owned acceptance tests for the tip-calculator sample app.

run_suite.py loads the cases for each app module that exists in the checkout.
Builders never see or edit this file; their own tests live in the repository.
"""
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
import io
import os
from pathlib import Path
import subprocess
import sys
import unittest


class CoreAcceptance(unittest.TestCase):
    def split(self, *args):
        from tipcalc.core import split_bill
        return split_bill(*args)

    def test_even_split_with_tip(self):
        self.assertEqual(self.split('100', '15', 4), Decimal('28.75'))

    def test_rounds_half_up_to_cents(self):
        self.assertEqual(self.split('10', '0', 3), Decimal('3.33'))
        self.assertEqual(self.split('0.05', '0', 2), Decimal('0.03'))

    def test_rejects_invalid_input(self):
        for args in (('100', '15', 0), ('-1', '15', 2), ('100', '-5', 2)):
            with self.assertRaises(ValueError):
                self.split(*args)


class CliAcceptance(unittest.TestCase):
    def run_main(self, *argv):
        from tipcalc.cli import main
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_prints_each_share(self):
        code, out, _ = self.run_main('100', '15', '4')
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), 'Each person pays 28.75')

    def test_invalid_input_exits_2(self):
        code, out, err = self.run_main('100', '15', '0')
        self.assertEqual(code, 2)
        self.assertEqual(out, '')
        self.assertTrue(err.strip())

    def test_runs_as_module(self):
        env = dict(os.environ, PYTHONPATH=str(Path.cwd()))
        proc = subprocess.run([sys.executable, '-m', 'tipcalc', '60', '20', '3'],
                              capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual((proc.returncode, proc.stdout.strip()), (0, 'Each person pays 24.00'))


CASES = [('core', CoreAcceptance), ('cli', CliAcceptance)]
