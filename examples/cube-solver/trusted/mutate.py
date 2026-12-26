#!/usr/bin/env python3
"""Trusted negative-control mutations for the Rubik's cube solver sample app.

    python mutate.py DEFECT CHECKOUT

Appends a wrapper to the builder's module in the given checkout, so the defect
works whatever the builder's implementation looks like. The factory then reruns
the check and requires the declared tests to fail.

Defects:
  drop-last-move    solve() returns its solution without the final move
  reverse-solution  solve() returns its moves in reverse order
  no-validation     parse_moves() returns [] for bad notation instead of raising
"""
from pathlib import Path
import sys

TARGETS = {
    'drop-last-move': ('solver.py', 'solve', '''
    return list(_factory_original(*args, **kwargs))[:-1]
'''),
    'reverse-solution': ('solver.py', 'solve', '''
    return list(reversed(list(_factory_original(*args, **kwargs))))
'''),
    'no-validation': ('cube.py', 'parse_moves', '''
    try:
        return _factory_original(*args, **kwargs)
    except ValueError:
        return []
'''),
}


def main(argv):
    if len(argv) != 2 or argv[0] not in TARGETS:
        print(__doc__, file=sys.stderr)
        return 2
    module, function, body = TARGETS[argv[0]]
    path = Path(argv[1]) / 'cubesolver' / module
    if not path.is_file():
        print('mutate: %s does not exist' % path, file=sys.stderr)
        return 1
    text = path.read_text(encoding='utf-8')
    text += ('\n\n# --- factory negative control: %s ---\n'
             '_factory_original = %s\n\n\n'
             'def %s(*args, **kwargs):%s' % (argv[0], function, function, body))
    path.write_text(text, encoding='utf-8')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
