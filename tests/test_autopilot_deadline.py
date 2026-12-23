"""The autopilot's --max-minutes is a hard limit on every child command (architecture review 4.4)."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import autopilot
from autopilot import Autopilot, StepTimeout

# A stand-in for factory.py: records that SIGTERM arrived (like runtime.interrupt), or ignores it.
CHILD = '''
import signal, sys, time
from pathlib import Path
marker = Path(sys.argv[-1])
def on_term(signum, frame):
    marker.write_text('terminated', encoding='utf-8')
    sys.exit(130)
mode = sys.argv[1]
if mode == 'ignore':
    for s in (signal.SIGTERM, getattr(signal, 'SIGBREAK', None)):
        if s is not None:
            signal.signal(s, signal.SIG_IGN)
else:
    for s in (signal.SIGTERM, getattr(signal, 'SIGBREAK', None)):
        if s is not None:
            signal.signal(s, on_term)
print('child started', flush=True)
if mode != 'quick':
    time.sleep(120)
'''


class DeadlineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.script = self.tmp / 'child.py'
        self.script.write_text(CHILD, encoding='utf-8')
        self.marker = self.tmp / 'marker'
        self.events = []
        self.pilot = Autopilot(self.tmp, self.tmp / 'home', {'timeout_seconds': 1}, execute=True, publish=False,
                               max_rounds=1, max_steps=5, max_minutes=1, out=self.events.append)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_child(self, mode, timeout):
        # factory(action, ...) runs `python FACTORY action --repo R ...`; the script reads mode and marker.
        with mock.patch.object(autopilot, 'FACTORY', self.script):
            return self.pilot.factory(mode, str(self.marker), timeout=timeout)

    def test_child_within_its_time_returns_normally(self):
        code, stdout, _ = self.run_child('quick', 30)
        self.assertEqual(code, 0)
        self.assertIn('child started', stdout)

    @unittest.skipUnless(os.name == 'posix', 'Windows: a sleeping child runs no SIGBREAK handler; see the next test')
    def test_hanging_child_is_terminated_at_the_deadline(self):
        started = time.monotonic()
        with self.assertRaises(StepTimeout) as caught:
            self.run_child('hang', 1.5)
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(caught.exception.action, 'hang')
        self.assertIn('child started', caught.exception.detail)
        # SIGTERM first, so the controller can record BLOCKED and release its lock.
        self.assertEqual(self.marker.read_text(encoding='utf-8'), 'terminated')

    def test_hanging_child_is_stopped_within_the_grace_on_every_platform(self):
        # On Windows CTRL_BREAK reaches Python only between bytecodes, so a child blocked in a
        # wait may not unwind; it is then killed when TERM_GRACE ends (docs/AUTOPILOT.md).
        started = time.monotonic()
        with mock.patch.object(autopilot, 'TERM_GRACE', 2), self.assertRaises(StepTimeout) as caught:
            self.run_child('hang', 1.5)
        self.assertLess(time.monotonic() - started, 20)
        self.assertIn('child started', caught.exception.detail)

    def test_child_that_ignores_sigterm_is_killed_after_the_grace(self):
        started = time.monotonic()
        with mock.patch.object(autopilot, 'TERM_GRACE', 1), self.assertRaises(StepTimeout):
            self.run_child('ignore', 1.5)
        self.assertLess(time.monotonic() - started, 20)
        self.assertFalse(self.marker.exists())

    def test_step_after_the_deadline_never_starts(self):
        self.pilot.deadline = time.monotonic() - 1
        memory = {'fingerprints': {}, 'attempted': {}, 'escalations': {}}
        with mock.patch.object(self.pilot, 'factory', side_effect=AssertionError('started')):
            with self.assertRaises(StepTimeout):
                self.pilot.step(1, memory, {'action': 'publish', 'ticket': 'A', 'key': 'publish:A', 'args': []})

    def test_interrupted_step_is_journaled_and_remembered(self):
        memory = {'fingerprints': {}, 'attempted': {}, 'escalations': {}}
        with mock.patch.object(self.pilot, 'factory', side_effect=StepTimeout('run', 42.0, 'partial')):
            with self.assertRaises(StepTimeout):
                self.pilot.step(2, memory, {'action': 'run', 'ticket': 'A', 'key': 'run', 'args': []})
        self.assertEqual(memory['attempted']['run'], 'interrupted at the run deadline')
        journal = [json.loads(line) for line in (self.tmp / 'home' / 'autopilot' / 'journal.jsonl').read_text(
            encoding='utf-8').splitlines()]
        self.assertEqual(journal[-1]['event'], 'timeout')
        self.assertEqual((journal[-1]['action'], journal[-1]['ticket'], journal[-1]['round']), ('run', 'A', 2))

    def test_step_is_given_only_the_time_left(self):
        memory = {'fingerprints': {}, 'attempted': {}, 'escalations': {}}
        self.pilot.deadline = time.monotonic() + 50
        with mock.patch.object(self.pilot, 'factory', return_value=(0, '', '')) as factory:
            self.pilot.step(1, memory, {'action': 'reconcile', 'ticket': None, 'key': 'reconcile', 'args': []})
        self.assertLessEqual(factory.call_args.kwargs['timeout'], 50)
        self.assertGreater(factory.call_args.kwargs['timeout'], 40)

    def test_loop_stops_with_a_reason_and_still_reports_the_inbox(self):
        reads = []

        class Pilot(Autopilot):
            def rounds(self, memory):
                self.rnd = 3
                raise StepTimeout('run', 10.0, '')

            def finish(self, memory, stop):
                reads.append((stop, self.rnd))
                return 3

        pilot = Pilot(self.tmp, self.tmp / 'home', {'timeout_seconds': 1}, execute=True, publish=False,
                      max_rounds=1, max_steps=5, max_minutes=1, out=self.events.append)
        self.assertEqual(pilot.loop(), 3)
        self.assertEqual(reads, [('time budget expired during run; the step was interrupted (see journal)', 3)])


@unittest.skipUnless(os.name == 'posix', 'process-group check uses POSIX signals')
class ProcessGroupTests(unittest.TestCase):
    def test_child_runs_in_its_own_process_group(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            script = tmp / 'child.py'
            script.write_text('import os; print(os.getpgid(0))', encoding='utf-8')
            pilot = Autopilot(tmp, tmp / 'home', {'timeout_seconds': 1}, execute=False, publish=False,
                              max_rounds=1, max_steps=0, max_minutes=1, out=lambda _: None)
            with mock.patch.object(autopilot, 'FACTORY', script):
                _, stdout, _ = pilot.factory('x')
            self.assertNotEqual(int(stdout.strip()), os.getpgid(0))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
