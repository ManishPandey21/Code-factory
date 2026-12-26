#!/usr/bin/env python3
"""Build a Rubik's cube solver with the factory, end to end.

Creates a throwaway application repository, configures the factory for it with a
trusted test runner, operator-owned acceptance tests and three deliberate-defect
negative controls, then drives two dependent tickets from examples/cube-solver/tickets:

  CUBE-001  cubesolver.cube (model + notation) and cubesolver.solver (at most 60 moves)
  CUBE-002  cubesolver.cli + python -m cubesolver "SCRAMBLE" (depends on CUBE-001)

Each ticket goes build -> cold checks -> negative controls -> two review lenses ->
READY (or AWAITING_HUMAN, which this pilot approves as the owner) -> merged into main
locally. Finally it solves a scramble and the superflip with the finished app and
verifies the ledger. Nothing is pushed; publication is previewed only.

    python scripts/cube_solver_pilot.py --agents scripted
        no model: a scripted builder copies a reference solution (proves the setup)
    python scripts/cube_solver_pilot.py --agents claude --model claude-sonnet-5-6 \\
        --tdd-skill /path/to/superpowers/skills/test-driven-development/SKILL.md
        real builders and reviewers through a signed-in Claude Code CLI

Exit code 0 means both tickets merged and the finished app solves cubes.
"""
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sample_app_pilot import App, pilot, run  # noqa: E402

SCRAMBLE = "D2 F' L U2 B R' D L2 F U' R2 B' L' D F2"
SUPERFLIP = "U R2 F B R B2 R U2 L B2 R U' D' R2 F R' L B2 U2 F2"


def solves(repo, py, scramble, solution):
    check = ('from cubesolver.cube import Cube, parse_moves; import sys; '
             'm = parse_moves(sys.argv[2]); '
             'sys.exit(0 if Cube().apply(sys.argv[1]).apply(m).is_solved() and len(m) <= 60 else 1)')
    return subprocess.run([py, '-c', check, scramble, solution], cwd=repo).returncode == 0


def smoke(repo, py):
    ok = True
    for scramble in (SCRAMBLE, SUPERFLIP):
        proc = run([py, '-m', 'cubesolver', scramble], repo, 'python -m cubesolver "%s"' % scramble)
        good = proc.returncode == 0 and solves(repo, py, scramble, proc.stdout.strip())
        print('  %d moves, %s' % (len(proc.stdout.split()), 'solves it' if good else 'DOES NOT SOLVE IT'))
        ok = ok and good
    bad = run([py, '-m', 'cubesolver', 'R X'], repo, 'python -m cubesolver "R X"')
    return ok and bad.returncode == 2


SOLVER = 'acceptance.solver'
CUBE_SOLVER = App(
    'cubesolver', 'cube-solver', ('CUBE-001', 'CUBE-002'),
    # Each defect names exactly the tests that exist after CUBE-001 and must fail;
    # CUBE-002's new CLI tests may fail too, since the factory allows new tests to.
    {'unit': ('drop-last-move', [(SOLVER, 'test_solves_a_single_turn'), (SOLVER, 'test_solves_the_superflip'),
                                 (SOLVER, 'test_solves_random_scrambles'), ('repo', 'tests/test_solver.py')]),
     'api': ('no-validation', [('acceptance.cube', 'test_rejects_bad_notation'), ('repo', 'tests/test_cube.py')]),
     'integration': ('reverse-solution', [(SOLVER, 'test_solves_the_superflip'),
                                          (SOLVER, 'test_solves_random_scrambles'), ('repo', 'tests/test_solver.py')])},
    ['cubesolver', 'tests'],
    "# cubesolver\n\nSolve a 3x3x3 Rubik's cube: `python -m cubesolver \"R U R' U'\"` prints the moves "
    'that solve that scramble.\nBuilt ticket by ticket by Infra Code Factory.\n',
    smoke)


if __name__ == '__main__':
    sys.exit(pilot(CUBE_SOLVER, __doc__))
