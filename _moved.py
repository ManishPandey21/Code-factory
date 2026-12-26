"""Keeps the factory's former top-level names working after the move to src/code_factory.

Each former module (`factory.py`, `records.py`, `api/`, ...) is now a few lines that call
`forward`. Imported, the old name becomes the very same module object as the new one, so
`import records` and `from code_factory import records` share state and patches. Run as a
script (`python factory.py ...`), it runs the moved module exactly as the old file ran.
"""
import importlib
import runpy
import sys
from pathlib import Path

SRC = str(Path(__file__).resolve().parent / 'src')
if SRC not in sys.path:
    sys.path.insert(0, SRC)


def forward(name, old, submodules=()):
    """Point the old name at code_factory.OLD, or run it when started as a script."""
    new = f'code_factory.{old}'
    if name == '__main__':
        runpy.run_module(new, run_name='__main__', alter_sys=True)
        return
    module = importlib.import_module(new)
    sys.modules[name] = module
    for sub in submodules:
        sys.modules[f'{name}.{sub}'] = importlib.import_module(f'{new}.{sub}')
