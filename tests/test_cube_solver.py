"""scripts/cube_solver_pilot.py: the Rubik's cube solver sample app builds end to end with scripted agents."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
PILOT = ROOT / 'scripts' / 'cube_solver_pilot.py'


def pilot(**env):
    proc = subprocess.run([sys.executable, str(PILOT), '--agents', 'scripted'], capture_output=True, text=True,
                          encoding='utf-8', env={**os.environ, **env}, timeout=1200)
    kept = re.search(r'^Sandbox kept at (.+)$', proc.stdout, re.M)
    if kept:
        shutil.rmtree(kept.group(1).strip(), ignore_errors=True)
    return proc


@unittest.skipIf(sys.version_info < (3, 10), 'the factory needs Python 3.10+')
class CubeSolverPilotTests(unittest.TestCase):
    def test_two_tickets_merge_and_the_app_solves_cubes(self):
        proc = pilot()
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out[-4000:])
        self.assertIn('CUBE-001: READY  reviews: spec=PASS, standards=PASS', out)
        self.assertIn('CUBE-002: READY  reviews: spec=PASS, standards=PASS', out)
        self.assertEqual(out.count('reviewed by a scripted fixture, not an AI model: spec, standards'), 2, out[-4000:])
        self.assertEqual(out.count('moves, solves it'), 2, out[-4000:])
        self.assertIn('PILOT PASSED', out)

    def test_solver_tests_that_miss_a_defect_are_blocked(self):
        proc = pilot(CUBE_WEAK_TESTS='1')
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 1, out[-4000:])
        self.assertIn('CUBE-001: BLOCKED', out)
        self.assertIn('Negative control did not fail the declared tests', out)
        self.assertNotIn('CUBE-002: READY', out)


if __name__ == '__main__':
    unittest.main()
