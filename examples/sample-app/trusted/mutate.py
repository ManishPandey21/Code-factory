#!/usr/bin/env python3
"""Trusted negative-control mutations for the tip-calculator sample app.

    python mutate.py DEFECT CHECKOUT

Appends a wrapper around ``split_bill`` to ``tipcalc/core.py`` in the given
checkout, so the defect works whatever the builder's implementation looks like.
The factory then reruns the check and requires the declared tests to fail.

Defects:
  off-by-a-cent    every share is one cent too high
  no-validation    invalid input returns 0.00 instead of raising ValueError
  ignore-tip       the tip percentage is treated as zero
"""
from pathlib import Path
import sys

WRAPPERS = {
    'off-by-a-cent': '''
    return _factory_original_split_bill(*args, **kwargs) + __import__('decimal').Decimal('0.01')
''',
    'no-validation': '''
    try:
        return _factory_original_split_bill(*args, **kwargs)
    except ValueError:
        return __import__('decimal').Decimal('0.00')
''',
    'ignore-tip': '''
    _factory_original_split_bill(*args, **kwargs)  # keep validation intact
    args = list(args)
    if len(args) >= 2:
        args[1] = 0
    else:
        kwargs['tip_percent'] = 0
    return _factory_original_split_bill(*args, **kwargs)
''',
}


def main(argv):
    if len(argv) != 2 or argv[0] not in WRAPPERS:
        print(__doc__, file=sys.stderr)
        return 2
    core = Path(argv[1]) / 'tipcalc' / 'core.py'
    if not core.is_file():
        print('mutate: %s does not exist' % core, file=sys.stderr)
        return 1
    text = core.read_text(encoding='utf-8')
    text += ('\n\n# --- factory negative control: %s ---\n'
             '_factory_original_split_bill = split_bill\n\n\n'
             'def split_bill(*args, **kwargs):%s' % (argv[0], WRAPPERS[argv[0]]))
    core.write_text(text, encoding='utf-8')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
