import unittest

from cubesolver.cube import Cube, invert, parse_moves


class NotationTest(unittest.TestCase):
    def test_parses_moves(self):
        self.assertEqual(parse_moves(" R U'  F2\tB "), ['R', "U'", 'F2', 'B'])
        self.assertEqual(parse_moves(''), [])

    def test_rejects_bad_notation(self):
        for text in ('R X', 'R3', 'r', "R''", 'RU', "U2'"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_moves(text)
                with self.assertRaises(ValueError):
                    Cube().apply(text)

    def test_invert(self):
        self.assertEqual(invert("R U' F2"), ['F2', 'U', "R'"])
        self.assertEqual(invert([]), [])


class CubeTest(unittest.TestCase):
    def test_turns(self):
        for face in 'UDFBLR':
            with self.subTest(face=face):
                self.assertFalse(Cube().apply(face).is_solved())
                self.assertTrue(Cube().apply([face] * 4).is_solved())
                self.assertEqual(Cube().apply(face + '2'), Cube().apply([face, face]))
                self.assertEqual(Cube().apply(face + "'"), Cube().apply([face] * 3))

    def test_group_orders(self):
        self.assertTrue(Cube().apply("R U R' U' " * 6).is_solved())
        self.assertTrue(Cube().apply('R U ' * 105).is_solved())
        self.assertFalse(Cube().apply('R U ' * 35).is_solved())

    def test_apply_returns_a_new_cube(self):
        cube = Cube()
        self.assertIsNot(cube.apply('R'), cube)
        self.assertTrue(cube.is_solved())
        self.assertEqual(len({Cube(), Cube().apply('R R R R'), Cube().apply('R')}), 2)

    def test_scramble_then_inverse_is_solved(self):
        scramble = "D2 F' L U2 B R' D L2 F U'"
        self.assertTrue(Cube().apply(scramble).apply(invert(scramble)).is_solved())


if __name__ == '__main__':
    unittest.main()
