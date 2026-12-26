"""Keeps the factory's former top-level names working after the move to src/code_factory.

Each former module (`factory.py`, `records.py`, `api/`, ...) is now a few lines that call
`forward`. Imported, the old name becomes the very same module object as the new one, so
`import records` and `from code_factory import records` share state and patches. Run as a
script (`python factory.py ...`), it runs the moved module exactly as the old file ran.
"""
import importlib
import pkgutil
import runpy
import sys
from pathlib import Path

SRC = str(Path(__file__).resolve().parent / 'src')
# First on the path, so another checkout's code_factory (say on PYTHONPATH) never stands in for this one.
while SRC in sys.path:
    sys.path.remove(SRC)
sys.path.insert(0, SRC)


def forward(name, old):
    """Point the old name at code_factory.OLD (and a package's modules), or run it as a script."""
    new = f'code_factory.{old}'
    if name == '__main__':
        runpy.run_module(new, run_name='__main__', alter_sys=True)
        return
    module = importlib.import_module(new)
    sys.modules[name] = module
    # A package's old submodule names (api.tickets, ...) must be the moved objects too, or
    # `import api.tickets` would load a second copy from the package's folder.
    for sub in pkgutil.iter_modules(getattr(module, '__path__', [])):
        sys.modules[f'{name}.{sub.name}'] = importlib.import_module(f'{new}.{sub.name}')
