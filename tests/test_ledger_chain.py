import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import ledger_chain  # noqa: E402
from records import connect, initialize_db, record  # noqa: E402


class LedgerChainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.path = self.home / 'ledger.sqlite3'

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, n, ticket='A'):
        with connect(self.home) as con:
            for i in range(n):
                record(con, ticket, 'PENDING', {'action': 'add', 'n': i})

    def verify(self, expect=None):
        return ledger_chain.verify_file(self.path, expect)

    def raw(self, sql, params=()):
        con = sqlite3.connect(self.path)
        with con:
            con.execute(sql, params)
        con.close()

    def test_new_events_are_chained_and_verify(self):
        initialize_db(self.home)
        fresh = self.verify()
        self.assertEqual((fresh['ok'], fresh['status'], fresh['problems']), (True, 'empty', []))
        self.write(5)
        result = self.verify()
        self.assertTrue(result['ok'], result)
        self.assertEqual((result['sealed'], result['backfilled'], result['head']['sequence']), (5, 0, 5))

    def test_edit_delete_and_insert_each_break_the_chain(self):
        initialize_db(self.home)
        self.write(6)
        self.raw("UPDATE events SET state='MERGED' WHERE sequence=3")
        self.assertIn('event #3 was edited after it was sealed', self.verify()['problems'])
        self.raw("UPDATE events SET state='PENDING' WHERE sequence=3")
        self.assertTrue(self.verify()['ok'])
        self.raw('DELETE FROM events WHERE sequence=4')
        self.assertIn('chain entry #4 has no event: the event was deleted', self.verify()['problems'])
        self.raw('DELETE FROM event_chain WHERE sequence=4')
        self.assertTrue(any('chain broken before #5' in p for p in self.verify()['problems']))
        self.raw("INSERT INTO events(sequence,ticket_id,state,at,details) VALUES(4,'A','MERGED',0,'{}')")
        self.assertTrue(any('#4 has no chain entry' in p for p in self.verify()['problems']))
        self.raw("INSERT INTO events(ticket_id,state,at,details) VALUES('A','MERGED',0,'{}')")
        self.assertTrue(any('newest event(s) from #7' in p for p in self.verify()['problems']))

    def test_saved_anchor_catches_a_full_rewrite_and_truncation(self):
        initialize_db(self.home)
        self.write(4)
        head = self.verify()['head']
        anchor = (head['sequence'], head['hash'])
        self.assertTrue(self.verify(anchor)['anchor']['matched'])
        # Rewrite an event and recompute every hash after it: the chain alone looks valid again.
        self.raw("UPDATE events SET details=? WHERE sequence=2", (json.dumps({'action': 'forged'}),))
        con = sqlite3.connect(self.path)
        with con:
            con.execute('DELETE FROM event_chain WHERE sequence>=2')
            ledger_chain.seal(con, 4)
        con.close()
        forged = self.verify()
        self.assertEqual(forged['problems'], [])
        self.assertFalse(self.verify(anchor)['ok'])
        self.assertIn('does not match', self.verify(anchor)['problems'][0])
        # Truncating the newest events is caught by an anchor past the head.
        self.raw('DELETE FROM events WHERE sequence=4')
        self.raw('DELETE FROM event_chain WHERE sequence=4')
        self.assertIn('past the chain head', self.verify((4, head['hash']))['problems'][0])
        with self.assertRaises(ValueError):
            ledger_chain.parse_anchor('4:nothex')

    def test_events_before_adoption_are_backfilled_in_order(self):
        con = sqlite3.connect(self.path)
        with con:
            con.execute('CREATE TABLE events (sequence INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT NOT NULL, '
                        'state TEXT NOT NULL, at REAL NOT NULL, details TEXT NOT NULL)')
            for i in range(3):
                con.execute("INSERT INTO events(ticket_id,state,at,details) VALUES('L','PENDING',?,'{}')", (i,))
        con.close()
        legacy = self.verify()
        self.assertEqual((legacy['ok'], legacy['status'], legacy['chained']), (True, 'unsealed', False))
        self.write(1)  # the first chained write seals the legacy rows too
        result = self.verify()
        self.assertTrue(result['ok'], result)
        self.assertEqual((result['sealed'], result['backfilled'], result['status']), (4, 3, 'sealed'))
        # Emptying the chain of a sealed ledger is tampering, not a return to "unsealed".
        self.raw('DELETE FROM event_chain')
        emptied = self.verify()
        self.assertEqual((emptied['ok'], emptied['status']), (False, 'broken'))
        self.assertIn('the chain was emptied', emptied['problems'][0])

    def test_concurrent_writers_keep_one_unbroken_chain(self):
        initialize_db(self.home)
        errors = []

        def writer(ticket):
            try:
                self.write(25, ticket)
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(exc)
        threads = [threading.Thread(target=writer, args=(t,)) for t in 'ABCD']
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        result = self.verify()
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['sealed'], 100)


if __name__ == '__main__':
    unittest.main()
