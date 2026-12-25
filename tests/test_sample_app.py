"""scripts/sample_app_pilot.py: the tip-calculator sample app builds end to end with scripted agents."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
PILOT = ROOT / 'scripts' / 'sample_app_pilot.py'


def pilot(**env):
    proc = subprocess.run([sys.executable, str(PILOT), '--agents', 'scripted'], capture_output=True, text=True,
                          encoding='utf-8', env={**os.environ, **env}, timeout=900)
    kept = re.search(r'^Sandbox kept at (.+)$', proc.stdout, re.M)
    if kept:
        shutil.rmtree(kept.group(1).strip(), ignore_errors=True)
    return proc


@unittest.skipIf(sys.version_info < (3, 10), 'the factory needs Python 3.10+')
class SampleAppPilotTests(unittest.TestCase):
    def test_two_tickets_merge_and_the_app_runs(self):
        proc = pilot()
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out[-4000:])
        self.assertIn('TIP-001: READY  reviews: spec=PASS, standards=PASS', out)
        self.assertIn('TIP-002: READY  reviews: spec=PASS, standards=PASS', out)
        # The scripted provider labels every review it produced; none passes as an AI review.
        self.assertEqual(out.count('reviewed by a scripted fixture, not an AI model: spec, standards'), 2, out[-4000:])
        self.assertIn('Each person pays 28.75', out)
        self.assertIn('PILOT PASSED', out)

    def test_builder_tests_that_miss_a_defect_are_blocked(self):
        proc = pilot(SAMPLE_APP_WEAK_TESTS='1')
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 1, out[-4000:])
        self.assertIn('TIP-001: BLOCKED', out)
        self.assertIn('Negative control did not fail the declared tests', out)
        self.assertNotIn('TIP-002: READY', out)


if __name__ == '__main__':
    unittest.main()
