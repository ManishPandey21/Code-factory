#!/usr/bin/env python3
"""Trusted test runner for the tip-calculator sample app; writes one JUnit XML file.

Operator-owned: it lives outside the application repository, so builders cannot
edit it, and the factory pins its bytes as a trusted tool.

    python run_suite.py JUNIT_PATH          # run from the checkout root
    python run_suite.py --compile           # preflight: byte-compile every .py file

The report holds three kinds of testcase, each with a stable name so the
verification policy can declare which ones a deliberate defect must fail:

* ``sanity/checkout``: always present, so even an empty base has an inventory;
* ``acceptance.<module>/<test>``: the operator's own acceptance tests
  (``acceptance.py`` beside this file) for each app module that exists;
* ``repo/tests/<file>``: one testcase per builder test file, passing only when
  every test in it passes (unittest, run in its own process).

Assertion failures become ``<failure type="AssertionError">``; anything else
(import errors, crashes, a file with no tests) becomes ``<error>``, which the
factory never accepts as proof that a test caught a defect.
"""
import compileall
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import traceback
import unittest
from xml.sax.saxutils import quoteattr, escape

HERE = Path(__file__).resolve().parent
SUITE = 'tipcalc'


def compile_only():
    skip = re.compile(r'[\\/]\.')  # .git, .infra-factory, .factory-test-output
    ok = compileall.compile_dir('.', quiet=1, rx=skip)
    return 0 if ok else 1


def acceptance_cases(root):
    """Load the operator's acceptance tests for the modules present in the checkout."""
    sys.path.insert(0, str(root))
    sys.path.insert(0, str(HERE))
    import acceptance
    loader = unittest.defaultTestLoader
    for module, case in acceptance.CASES:
        if (root / 'tipcalc' / (module + '.py')).is_file():
            for name in loader.getTestCaseNames(case):
                yield 'acceptance.' + module, name, case(name)


def run_case(test):
    result = unittest.TestResult()
    test.run(result)
    if result.failures:
        return 'failure', result.failures[0][1]
    if result.errors or result.skipped or result.expectedFailures or result.unexpectedSuccesses:
        detail = (result.errors or [(None, 'skipped or unexpected result')])[0][1]
        return 'error', detail
    return 'passed', ''


def run_repo_file(root, path):
    env = dict(os.environ, PYTHONPATH=str(root), PYTHONDONTWRITEBYTECODE='1')
    proc = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-p', path.name],
                          cwd=root, env=env, capture_output=True, text=True, timeout=300)
    out = proc.stderr + proc.stdout
    ran = re.search(r'^Ran (\d+) tests?', out, re.M)
    summary = re.search(r'^FAILED \(([^)]*)\)', out, re.M)
    if proc.returncode == 0 and ran and int(ran.group(1)) > 0 and 'skipped' not in out.split('Ran ')[-1]:
        return 'passed', ''
    if summary and 'errors=' not in summary.group(1) and 'failures=' in summary.group(1):
        return 'failure', out[-4000:]
    return 'error', out[-4000:] or 'no tests ran'


def main(argv):
    if argv == ['--compile']:
        return compile_only()
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    junit = Path(argv[0])
    root = Path.cwd()
    cases = []
    sanity = 'passed' if (root / 'README.md').is_file() else 'failure'
    cases.append(('sanity', 'checkout', sanity, '' if sanity == 'passed' else 'README.md is missing'))
    try:
        for classname, name, test in acceptance_cases(root):
            cases.append((classname, name, *run_case(test)))
    except Exception:
        cases.append(('acceptance', 'load', 'error', traceback.format_exc()))
    for path in sorted((root / 'tests').glob('test_*.py')) if (root / 'tests').is_dir() else []:
        cases.append(('repo', 'tests/' + path.name, *run_repo_file(root, path)))

    failures = sum(c[2] == 'failure' for c in cases)
    errors = sum(c[2] == 'error' for c in cases)
    lines = ['<?xml version="1.0" encoding="utf-8"?>',
             '<testsuites><testsuite name=%s tests="%d" failures="%d" errors="%d" skipped="0">' % (
                 quoteattr(SUITE), len(cases), failures, errors)]
    for classname, name, status, detail in cases:
        lines.append('<testcase classname=%s name=%s>' % (quoteattr(classname), quoteattr(name)))
        if status == 'failure':
            lines.append('<failure type="AssertionError" message="assertion failed">%s</failure>' % escape(detail))
        elif status == 'error':
            lines.append('<error type="RuntimeError" message="not an assertion">%s</error>' % escape(detail))
        lines.append('</testcase>')
    lines.append('</testsuite></testsuites>')
    junit.parent.mkdir(parents=True, exist_ok=True)
    junit.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    for classname, name, status, detail in cases:
        print('%-8s %s/%s' % (status.upper(), classname, name))
        if detail:
            print(detail.rstrip()[-1500:])
    return 1 if failures or errors else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
