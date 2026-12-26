import random
import unittest

from cubesolver.cube import Cube, parse_moves
from cubesolver.solver import solve

SUPERFLIP = "U R2 F B R B2 R U2 L B2 R U' D' R2 F R' L B2 U2 F2"


class SolverTest(unittest.TestCase):
    def assert_solves(self, scramble):
        cube = Cube().apply(scramble)
        solution = solve(cube)
        self.assertEqual(parse_moves(' '.join(solution)), solution)
        self.assertLessEqual(len(solution), 60)
        self.assertTrue(cube.apply(solution).is_solved(), (scramble, solution))

    def test_solved_cube(self):
        self.assertEqual(solve(Cube()), [])

    def test_short_scrambles(self):
        for scramble in ('R', "R U", "F R U' B2", "R U R' U'"):
            with self.subTest(scramble=scramble):
                self.assert_solves(scramble)

    def test_superflip(self):
        self.assert_solves(SUPERFLIP)

    def test_random_scrambles(self):
        rnd = random.Random(1)
        for _ in range(2):
            self.assert_solves(' '.join(rnd.choice('UDFBLR') + rnd.choice(['', "'", '2']) for _ in range(30)))


if __name__ == '__main__':
    unittest.main()
