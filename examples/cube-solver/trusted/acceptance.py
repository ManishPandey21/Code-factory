"""Operator-owned acceptance tests for the Rubik's cube solver sample app.

run_suite.py loads the cases for each app module that exists in the checkout.
Builders never see or edit this file; their own tests live in the repository.
Every check here is independent of how the builder represents the cube: it only
uses the public API (Cube, parse_moves, invert, solve, main) and group facts
that hold for any correct 3x3x3 model.
"""
from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import random
import subprocess
import sys
import time
import unittest

FACES = 'UDFBLR'
SUPERFLIP = "U R2 F B R B2 R U2 L B2 R U' D' R2 F R' L B2 U2 F2"
MAX_MOVES = 60
MAX_SECONDS = 30


def scrambles(count, length=25, seed=2026):
    rnd = random.Random(seed)
    return [' '.join(rnd.choice(FACES) + rnd.choice(('', "'", '2')) for _ in range(length))
            for _ in range(count)]


class CubeAcceptance(unittest.TestCase):
    def setUp(self):
        from cubesolver import cube
        self.cube = cube

    def test_new_cube_is_solved(self):
        self.assertTrue(self.cube.Cube().is_solved())
        self.assertFalse(self.cube.Cube().apply('R').is_solved())

    def test_quarter_and_half_turns(self):
        Cube = self.cube.Cube
        for face in FACES:
            with self.subTest(face=face):
                self.assertTrue(Cube().apply(' '.join([face] * 4)).is_solved())
                self.assertEqual(Cube().apply(face + '2'), Cube().apply(face + ' ' + face))
                self.assertEqual(Cube().apply(face + "'"), Cube().apply(' '.join([face] * 3)))

    def test_known_group_orders(self):
        Cube = self.cube.Cube
        self.assertTrue(Cube().apply("R U R' U' " * 6).is_solved())
        self.assertFalse(Cube().apply("R U R' U' " * 3).is_solved())
        self.assertTrue(Cube().apply('R U ' * 105).is_solved())
        for divisor in (3, 5, 7, 15, 21, 35):
            self.assertFalse(Cube().apply('R U ' * divisor).is_solved(), divisor)
        self.assertNotEqual(Cube().apply('R U'), Cube().apply('U R'))

    def test_invert_undoes_moves(self):
        Cube = self.cube.Cube
        for scramble in scrambles(3):
            undo = self.cube.invert(scramble)
            self.assertTrue(Cube().apply(scramble).apply(undo).is_solved())
            self.assertTrue(Cube().apply(undo).apply(scramble).is_solved())
        self.assertEqual(self.cube.invert("R U' F2"), ['F2', 'U', "R'"])

    def test_apply_accepts_tokens_and_returns_a_new_cube(self):
        Cube = self.cube.Cube
        start = Cube()
        turned = start.apply(['R', "U'"])
        self.assertTrue(start.is_solved())
        self.assertEqual(turned, Cube().apply("R U'"))

    def test_parses_notation(self):
        self.assertEqual(self.cube.parse_moves("  R U'\tF2  B "), ['R', "U'", 'F2', 'B'])
        self.assertEqual(self.cube.parse_moves(''), [])

    def test_rejects_bad_notation(self):
        for text in ('R X', 'R3', 'r', "R''", 'RU', 'U2\''):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    self.cube.parse_moves(text)
                with self.assertRaises(ValueError):
                    self.cube.Cube().apply(text)


class SolverAcceptance(unittest.TestCase):
    def setUp(self):
        from cubesolver.cube import Cube, parse_moves
        from cubesolver.solver import solve
        self.Cube, self.parse, self.solve = Cube, parse_moves, solve

    def check_solves(self, scramble):
        cube = self.Cube().apply(scramble)
        started = time.monotonic()
        solution = list(self.solve(cube))
        self.assertLess(time.monotonic() - started, MAX_SECONDS, scramble)
        self.assertEqual(self.parse(' '.join(solution)), solution)
        self.assertLessEqual(len(solution), MAX_MOVES, scramble)
        self.assertTrue(cube.apply(solution).is_solved(), 'solution %r does not solve %r' % (solution, scramble))

    def test_solved_cube_needs_no_moves(self):
        self.assertEqual(list(self.solve(self.Cube())), [])

    def test_solves_a_single_turn(self):
        self.check_solves('R')
        self.check_solves("F'")

    def test_solves_the_superflip(self):
        self.check_solves(SUPERFLIP)

    def test_solves_random_scrambles(self):
        for scramble in scrambles(3):
            self.check_solves(scramble)


class CliAcceptance(unittest.TestCase):
    def run_main(self, *argv):
        from cubesolver.cli import main
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def assert_solves(self, scramble, line):
        from cubesolver.cube import Cube
        self.assertTrue(Cube().apply(scramble).apply(line).is_solved(), (scramble, line))

    def test_prints_a_solution(self):
        code, out, err = self.run_main("R U R' U' F2")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assert_solves("R U R' U' F2", out.strip())

    def test_already_solved(self):
        self.assertEqual(self.run_main("R R'")[:2], (0, 'Already solved\n'))

    def test_bad_input_exits_2(self):
        for argv in (('R X',), (), ('R', 'U')):
            with self.subTest(argv=argv):
                code, out, err = self.run_main(*argv)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.strip())

    def test_runs_as_module(self):
        env = dict(os.environ, PYTHONPATH=str(Path.cwd()))
        proc = subprocess.run([sys.executable, '-m', 'cubesolver', SUPERFLIP],
                              capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assert_solves(SUPERFLIP, proc.stdout.strip())


CASES = [('cube', CubeAcceptance), ('solver', SolverAcceptance), ('cli', CliAcceptance)]
