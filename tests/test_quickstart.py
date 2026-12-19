from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]


class QuickstartTests(unittest.TestCase):
    def test_quickstart_takes_both_examples_to_ready(self):
        p = subprocess.run([sys.executable, str(ROOT / 'examples/quickstart.py')], capture_output=True,
                           text=True, encoding='utf-8', cwd=str(ROOT / 'tests'), timeout=600)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn('2 of 2 tickets READY.', p.stdout)
        self.assertIn('"status": "sealed"', p.stdout)
        self.assertIn('"dry_run": true, "ticket": "DEMO-001"', p.stdout)


if __name__ == '__main__':
    unittest.main()
