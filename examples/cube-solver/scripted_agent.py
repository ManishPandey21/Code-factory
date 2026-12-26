"""Scripted stand-in for builder and reviewer agents. Never presented as an AI model run.

Used by ``scripts/cube_solver_pilot.py --agents scripted`` to prove the cube-solver
tickets, trusted runner, acceptance tests and negative controls work end to end
without a signed-in agent CLI. The builder copies the known-good reference solution
from ``reference/<ticket>/`` (or, with CUBE_WEAK_TESTS=1, one whose solver tests only
check the solved cube, which the drop-last-move control must block); the reviewer
passes, citing the tests the controller actually observed.

It runs through the bridge's scripted provider (providers/scripted.py), which records
every run as scripted, with no model and no token usage.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

REFERENCE = Path(__file__).resolve().parent / 'reference'
REVIEWED_TEST = {'CUBE-001': 'tests/test_solver.py', 'CUBE-002': 'tests/test_cli.py'}
WEAK_SOLVER_TESTS = '''import unittest

from cubesolver.cube import Cube
from cubesolver.solver import solve


class SolverTest(unittest.TestCase):
    def test_solved_cube(self):
        self.assertEqual(solve(Cube()), [])


if __name__ == '__main__':
    unittest.main()
'''


def ticket_from(prompt):
    return json.JSONDecoder().raw_decode(prompt[prompt.index('{'):])[0]


def _data_block(label, prompt):
    # The factory fences agent inputs as <<DATA LABEL nonce>> ... <<END LABEL nonce>>.
    match = re.search(r'^<<DATA ' + label + r' ([0-9a-f]{16})>>\n(.*?)\n<<END ' + label + r' \1>>$',
                      prompt, re.M | re.S)
    if match is None:
        raise ValueError('no ' + label + ' data block in the prompt')
    return match.group(2)


def build(ticket):
    source = REFERENCE / ticket['id']
    for path in sorted(p for p in source.rglob('*') if p.is_file() and '__pycache__' not in p.parts):
        target = Path(path.relative_to(source))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    if os.environ.get('CUBE_WEAK_TESTS') and ticket['id'] == 'CUBE-001':
        Path('tests/test_solver.py').write_text(WEAK_SOLVER_TESTS, encoding='utf-8')
    print('Scripted fixture wrote the reference solution for ' + ticket['id'])


def review(ticket, prompt):
    git = lambda *a: subprocess.check_output(['git', *a], text=True, encoding='utf-8').strip()
    evidence = json.loads(_data_block('COLD_TEST_EVIDENCE', prompt))
    check = evidence['checks'][0]
    wanted = json.dumps(['cubesolver', 'repo', REVIEWED_TEST[ticket['id']]], separators=(',', ':'))
    ids = [t['id'] for t in check['counts']['tests']]
    test = wanted if wanted in ids else ids[0]
    return {'verdict': 'PASS', 'reviewed_head': git('rev-parse', 'HEAD'), 'base': git('rev-parse', 'HEAD^'),
            'findings': [], 'evidence_digest': evidence['digest'], 'tests_confirmed': True,
            'covered_files': evidence['files'],
            'acceptance_covered': list(range(len(evidence['acceptance']))),
            'acceptance_tests': [{'acceptance': i, 'tests': [{'check': check['id'], 'test': test}]}
                                 for i in range(len(evidence['acceptance']))]}


def main(argv):
    prompt = sys.stdin.read()
    ticket = ticket_from(prompt)
    if argv[0] == 'builder':
        build(ticket)
    else:
        print(json.dumps(review(ticket, prompt)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
