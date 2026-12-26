"""Review 4.7: every write of tickets.state follows one transition table."""
from pathlib import Path
import re
import sqlite3
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src' / 'code_factory'   # the moved modules; the names in ROOT only forward to them
sys.path.insert(0, str(ROOT))
import ticket_states
from runtime import FactoryError
import test_factory


class TableTests(unittest.TestCase):
    def test_every_state_has_a_row_and_targets_are_known(self):
        self.assertEqual(set(ticket_states.TRANSITIONS), set(ticket_states.STATES))
        for targets in ticket_states.TRANSITIONS.values():
            self.assertLessEqual(targets, set(ticket_states.STATES))

    def test_paths_the_factory_never_takes_are_refused(self):
        for current, target in [('MERGED', 'PENDING'), ('MERGED', 'REJECTED'), ('REJECTED', 'READY'),
                                ('REJECTED', 'PENDING'), ('PENDING', 'READY'), ('PENDING', 'MERGED'),
                                ('RUNNING', 'READY'), ('RUNNING', 'PENDING'), ('REVIEWING', 'PENDING')]:
            with self.assertRaises(FactoryError, msg=(current, target)):
                ticket_states.check('A', current, target)

    def test_unknown_target_is_refused(self):
        with self.assertRaisesRegex(FactoryError, 'Unknown ticket state'):
            ticket_states.check('A', 'PENDING', 'DONE')

    def test_state_writes_outside_records_update_are_checked(self):
        # A direct UPDATE of tickets.state must follow a ticket_states.check call within a few lines.
        for name in ('factory.py', 'records.py', 'dispatch.py', 'repair.py', 'goals.py', 'planner.py'):
            lines = (SRC / name).read_text(encoding='utf-8').splitlines()
            for i, line in enumerate(lines):
                if re.search(r"UPDATE tickets SET state", line):
                    window = '\n'.join(lines[max(0, i - 8):i])
                    self.assertIn('ticket_states.check', window, f'{name}:{i + 1}')


class EnforcedTests(unittest.TestCase):
    setUp = test_factory.FactoryTests.setUp
    tearDown = test_factory.FactoryTests.tearDown
    git = test_factory.FactoryTests.git
    commit = test_factory.FactoryTests.commit
    cli = test_factory.FactoryTests.cli
    add = test_factory.FactoryTests.add
    states = test_factory.FactoryTests.states

    def test_update_refuses_an_illegal_move_and_writes_nothing(self):
        from records import update
        from runtime import locations
        self.add('A')
        home = locations(self.repo)[1]
        before = self.events_count(home)
        with self.assertRaisesRegex(FactoryError, 'cannot move from PENDING to MERGED'):
            update(home, 'A', 'MERGED')
        self.assertEqual(self.states()['A']['state'], 'PENDING')
        self.assertEqual(self.events_count(home), before)

    def test_normal_lifecycle_still_runs(self):
        self.add('A')
        self.cli('run', '--execute')
        self.assertEqual(self.states()['A']['state'], 'READY')

    def events_count(self, home):
        con = sqlite3.connect(home / 'ledger.sqlite3')
        try:
            return con.execute('SELECT COUNT(*) FROM events').fetchone()[0]
        finally:
            con.close()


if __name__ == '__main__':
    unittest.main()
