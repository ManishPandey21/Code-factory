"""Names reached through the factory module object must exist on it.

repair.repair_candidate receives the factory module as `f` and calls `f.<name>`. Linters
cannot see those uses, so an import that looks unused in factory.py may be load-bearing.
"""
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import factory  # noqa: E402


class FactoryModuleSurfaceTests(unittest.TestCase):
    def test_every_name_repair_reaches_through_factory_exists(self):
        used = set(re.findall(r'\bf\.([A-Za-z_]\w*)', (ROOT / 'repair.py').read_text(encoding='utf-8')))
        self.assertTrue(used, 'repair.py no longer reaches factory through `f`; update this test')
        missing = sorted(n for n in used if not hasattr(factory, n))
        self.assertEqual(missing, [], 'factory.py must import (and mark # noqa: F401) these names')


if __name__ == '__main__':
    unittest.main()
