"""Command line: python -m cubesolver "SCRAMBLE" prints the moves that solve it."""
import sys

from cubesolver.cube import Cube
from cubesolver.solver import solve

USAGE = 'usage: python -m cubesolver "SCRAMBLE"   (for example "R U R\' U\'")'


def main(argv):
    if len(argv) != 1:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        cube = Cube().apply(argv[0])
    except ValueError as exc:
        print('error: %s' % exc, file=sys.stderr)
        return 2
    solution = solve(cube)
    print(' '.join(solution) if solution else 'Already solved')
    return 0
