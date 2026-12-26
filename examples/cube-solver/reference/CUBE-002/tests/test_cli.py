import io
import unittest
from contextlib import redirect_stderr, redirect_stdout

from cubesolver.cli import main
from cubesolver.cube import Cube


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CliTest(unittest.TestCase):
    def test_prints_a_solution(self):
        code, out, err = run("R U R' U' F2")
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(len(out.splitlines()), 1)
        self.assertTrue(Cube().apply("R U R' U' F2").apply(out).is_solved())

    def test_already_solved(self):
        self.assertEqual(run("R R'"), (0, 'Already solved\n', ''))
        self.assertEqual(run(''), (0, 'Already solved\n', ''))

    def test_bad_input_exits_2(self):
        for argv in (('R X',), (), ('R', 'U')):
            with self.subTest(argv=argv):
                code, out, err = run(*argv)
                self.assertEqual((code, out), (2, ''))
                self.assertTrue(err.strip())


if __name__ == '__main__':
    unittest.main()
