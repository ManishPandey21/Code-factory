"""Versioned ledger migrations: fresh installs, upgrades of older ledgers, refusals and recovery."""
import contextlib
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import control_plane_api as api  # noqa: E402
import ledger_chain  # noqa: E402
import migrations  # noqa: E402
from records import connect, initialize_db, record  # noqa: E402
from runtime import FactoryError  # noqa: E402

FIXTURES = ROOT / 'tests' / 'fixtures'
# Ledgers written by released code (examples/DEMO-001.json added, held and released), dumped as SQL.
LEGACY = ('ledger-0.4.2.sql', 'ledger-0.5.0.sql', 'ledger-pre-migrations.sql')
BAD = migrations.STEPS + ((2, 'broken', (('sql', 'CREATE TABLE half_done (x INTEGER)'), ('sql', 'NOT SQL'))),)


def schema(path):
    """Tables, their columns and their indexes, independent of column order."""
    with contextlib.closing(sqlite3.connect(path)) as con:
        tables = sorted(r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name!='sqlite_sequence'"))
        return {t: (sorted(tuple(r[1:]) for r in con.execute(f'PRAGMA table_info({t})')),
                    sorted((r[1], r[2]) for r in con.execute(f'PRAGMA index_list({t})')))
                for t in tables}


def rows(path, tables):
    """Every row of ``tables`` (a ``schema()`` result), reading only the columns listed there."""
    with contextlib.closing(sqlite3.connect(path)) as con:
        return {t: con.execute(f'SELECT {",".join(c[0] for c in cols)} FROM {t} ORDER BY rowid').fetchall()
                for t, (cols, _) in tables.items()}


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.path = self.home / 'ledger.sqlite3'

    def tearDown(self):
        self.tmp.cleanup()

    def sql(self, statement, params=()):
        with contextlib.closing(sqlite3.connect(self.path)) as con, con:
            return con.execute(statement, params).fetchall()

    def load(self, name):
        with contextlib.closing(sqlite3.connect(self.path)) as con:
            con.executescript((FIXTURES / name).read_text(encoding='utf-8'))

    def fresh_schema(self):
        with tempfile.TemporaryDirectory() as other:
            initialize_db(Path(other))
            return schema(Path(other) / 'ledger.sqlite3')

    def backups(self):
        return sorted(p.name for p in self.home.glob('ledger.sqlite3.pre-v*.bak'))

    def test_fresh_install_records_the_baseline(self):
        self.assertEqual(migrations.migrate(self.home), [1])
        self.assertEqual(self.sql('PRAGMA user_version'), [(1,)])
        (version, name, digest), = self.sql('SELECT version,name,checksum FROM schema_migrations')
        self.assertEqual((version, name), (1, 'baseline'))
        self.assertEqual(digest, migrations.checksum(*migrations.STEPS[0]))
        self.assertEqual(self.backups(), [])  # nothing to back up on a new ledger
        for table in ('tickets', 'events', 'event_chain', 'goals', 'assets', 'exploration', 'proposals',
                      'repair_requests', 'ticket_controls', 'issue_links'):
            self.assertIn(table, schema(self.path))

    def test_second_run_writes_nothing(self):
        initialize_db(self.home)
        before = self.path.read_bytes()
        self.assertEqual(migrations.migrate(self.home), [])
        initialize_db(self.home)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.sql('SELECT COUNT(*) FROM schema_migrations'), [(1,)])

    def test_legacy_ledgers_converge_to_the_fresh_schema_without_changing_rows(self):
        fresh = self.fresh_schema()
        for name in LEGACY:
            with self.subTest(name):
                self.tmp.cleanup(); self.tmp = tempfile.TemporaryDirectory(); self.home = Path(self.tmp.name)
                self.path = self.home / 'ledger.sqlite3'
                self.load(name)
                old = schema(self.path)
                before_rows = rows(self.path, old)
                before_verify = ledger_chain.verify_file(self.path)
                self.assertEqual(migrations.migrate(self.home), [1])
                upgraded = schema(self.path)
                if 'event_chain' in old:
                    self.assertEqual(upgraded, fresh)
                else:  # from before the chain: the next recorded event creates and seals it
                    self.assertEqual(upgraded, {t: v for t, v in fresh.items() if t != 'event_chain'})
                self.assertEqual(rows(self.path, old), before_rows)  # same rows, hashes and sequence numbers
                self.assertEqual(ledger_chain.verify_file(self.path), before_verify)
                # The backup is the ledger as it was, readable on its own.
                backup, = self.backups()
                self.assertEqual(schema(self.home / backup), old)
                self.assertEqual(rows(self.home / backup, old), before_rows)
                # The upgraded ledger keeps working: a new event chains onto the old ones.
                with connect(self.home) as con:
                    record(con, 'DEMO-001', 'PENDING', {'action': 'note'})
                after = ledger_chain.verify_file(self.path)
                self.assertEqual((after['ok'], after['status'], after['sealed']), (True, 'sealed', 4))
                self.assertEqual(schema(self.path), fresh)

    def test_failed_step_rolls_back_everything(self):
        self.load('ledger-pre-migrations.sql')
        before = rows(self.path, schema(self.path))
        with self.assertRaises(sqlite3.OperationalError):
            migrations.migrate(self.home, BAD)
        self.assertEqual(self.sql('PRAGMA user_version'), [(0,)])
        tables = schema(self.path)
        self.assertNotIn('half_done', tables)
        self.assertNotIn('schema_migrations', tables)
        self.assertNotIn('repair_requests', tables)  # step 1 ran in the same transaction and was undone
        self.assertEqual(rows(self.path, tables), before)
        # Recovery: the code without the broken step upgrades the same ledger normally.
        self.assertEqual(migrations.migrate(self.home), [1])

    def test_newer_ledger_is_refused_unchanged(self):
        initialize_db(self.home)
        self.sql('PRAGMA user_version=7')
        before = self.path.read_bytes()
        with self.assertRaisesRegex(FactoryError, 'version 7 is newer than this factory supports'):
            initialize_db(self.home)
        self.assertEqual(self.path.read_bytes(), before)
        self.sql('PRAGMA user_version=1')
        self.sql("INSERT INTO schema_migrations VALUES(2,'future','x',0)")
        with self.assertRaisesRegex(FactoryError, 'version 2 is newer'):
            initialize_db(self.home)

    def test_changed_or_missing_applied_migration_is_refused(self):
        initialize_db(self.home)
        self.sql("UPDATE schema_migrations SET checksum='0' WHERE version=1")
        with self.assertRaisesRegex(FactoryError, 'migration 1 \\(baseline\\) does not match'):
            initialize_db(self.home)
        self.sql("UPDATE schema_migrations SET checksum=?, name='renamed' WHERE version=1",
                 (migrations.checksum(*migrations.STEPS[0]),))
        with self.assertRaisesRegex(FactoryError, 'does not match'):
            initialize_db(self.home)
        self.sql('DELETE FROM schema_migrations')
        with self.assertRaisesRegex(FactoryError, 'history is incomplete'):
            initialize_db(self.home)

    def test_step_list_must_be_sequential_and_unique(self):
        ops = (('sql', 'SELECT 1'),)
        with self.assertRaisesRegex(ValueError, '1..N'):
            migrations.check_steps(((1, 'a', ops), (3, 'b', ops)))
        with self.assertRaisesRegex(ValueError, 'unique name'):
            migrations.check_steps(((1, 'a', ops), (2, 'a', ops)))
        with self.assertRaisesRegex(ValueError, 'unknown operation'):
            migrations.check_steps(((1, 'a', (('drop', 'tickets'),)),))
        with self.assertRaisesRegex(ValueError, 'unknown operation'):
            migrations.check_steps(((1, 'a', (('add_column', 'tickets; --', 'x', 'TEXT'),)),))

    def test_released_baseline_is_unchanged(self):
        # Ledgers already upgraded store this value; editing step 1 would make them all refuse writes.
        self.assertEqual(migrations.checksum(*migrations.STEPS[0]),
                         'e2ce4b130fab0364d4bf5f8a7a35b7cbc5652286782e5ebe7331e6c9dfb3df4a')

    def test_failed_backup_leaves_no_partial_copy(self):
        self.load('ledger-pre-migrations.sql')
        class Failing(sqlite3.Connection):
            def backup(self, *args, **kwargs):
                raise sqlite3.OperationalError('disk full')
        real = sqlite3.connect
        with mock.patch('sqlite3.connect', lambda *a, **k: real(*a, factory=Failing, **k)):
            with self.assertRaises(sqlite3.OperationalError):
                migrations.migrate(self.home)
        self.assertEqual(self.backups(), [])
        self.assertEqual(self.sql('PRAGMA user_version'), [(0,)])

    def test_checksum_covers_name_and_operations(self):
        version, name, ops = migrations.STEPS[0]
        digest = migrations.checksum(version, name, ops)
        self.assertNotEqual(digest, migrations.checksum(version, 'other', ops))
        self.assertNotEqual(digest, migrations.checksum(version, name, ops[:-1]))

    def test_chain_module_and_baseline_agree_on_the_chain_table(self):
        statements = [op[1] for op in migrations.STEPS[0][2] if op[0] == 'chain']
        self.assertIn(ledger_chain.SCHEMA, statements)

    def test_the_up_to_date_check_reads_one_snapshot(self):
        # Another process migrating between the history read and the user_version read used to
        # make a current ledger look incomplete (seen once on Windows CI).
        self.load('ledger-pre-migrations.sql')
        real, other = migrations._applied, []

        def applied_then_race(con):
            found = real(con)
            if not other:
                other.append(threading.Thread(target=lambda: other.append(migrations.migrate(self.home))))
                other[0].start()
                other[0].join(1)   # with one snapshot it cannot commit until this read ends
            return found
        with mock.patch.object(migrations, '_applied', applied_then_race):
            applied = migrations.migrate(self.home)
        other[0].join(60)
        self.assertEqual(sorted([applied, other[1]]), [[], [1]])
        self.assertEqual(self.sql('SELECT version FROM schema_migrations'), [(1,)])

    def test_concurrent_upgrades_apply_once(self):
        self.load('ledger-pre-migrations.sql')
        start, results, errors = threading.Barrier(4), [], []

        def run():
            try:
                start.wait()
                results.append(migrations.migrate(self.home))
            except Exception as exc:  # pragma: no cover - reported below
                errors.append(exc)
        threads = [threading.Thread(target=run) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(sorted(results), [[], [], [], [1]])
        self.assertEqual(self.sql('SELECT version FROM schema_migrations'), [(1,)])
        self.assertEqual(len(self.backups()), 1)

    def test_readers_do_not_migrate_and_show_the_same_with_empty_tables(self):
        self.load('ledger-pre-migrations.sql')
        before = self.path.read_bytes()
        views = {
            'queue': lambda: api.queue(self.home),
            'goals': lambda: api.goals(self.home),
            'graph': lambda: api.graph(self.home),
            'ticket': lambda: api.ticket_detail(self.home, None, 'DEMO-001'),
            'audit': lambda: api.audit(self.home),
        }
        legacy = {name: view() for name, view in views.items()}
        self.assertEqual(self.path.read_bytes(), before)  # reading wrote nothing and migrated nothing
        self.assertEqual(self.sql('PRAGMA user_version'), [(0,)])
        migrations.migrate(self.home)
        for name, view in views.items():
            with self.subTest(name):
                self.assertEqual(view(), legacy[name])


if __name__ == '__main__':
    unittest.main()
