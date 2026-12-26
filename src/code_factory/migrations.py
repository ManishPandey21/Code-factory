"""Versioned schema migrations for the factory ledger (``ledger.sqlite3``).

This module owns the ledger's schema. Each step has a version (1, 2, 3, ... with no gaps), a name
and a tuple of operations; its checksum is the SHA-256 of all three. ``migrate`` records every
applied step in ``schema_migrations`` (version, name, checksum, applied time) and mirrors the
latest version in ``PRAGMA user_version``. ``schema_migrations`` is not part of the event hash
chain: migrating never adds, changes or removes an event, a chain row or a ticket row, so
``ledger-verify`` gives the same result before and after.

``migrate`` refuses, without writing, a ledger that is newer than this code, one whose applied
steps were changed or are missing, and one whose recorded version disagrees with its steps. It
applies all pending steps in one ``BEGIN IMMEDIATE`` transaction, so concurrent callers wait
for each other, and a failure rolls the ledger back to where it was. Before changing a ledger
that already holds tables, it copies the file with SQLite's backup API
(``ledger.sqlite3.pre-v<N>-<UTC time>.bak``). Read-only readers never call it.
Recovery is described in ``docs/LEDGER_MIGRATIONS.md``.

Operations: ``('sql', statement)`` runs a statement; ``('add_column', table, column, decl)``
adds a column only when the table lacks it; ``('chain', statement)`` creates the event chain
table except in a ledger from before the chain, one with events and no chain table.
``ledger-verify`` reports such a ledger as "unsealed", and an empty chain table next to its
events as "broken"; its next recorded event creates the table and seals the old events
(``ledger_chain.seal``), as it did before migrations. Every operation in step 1 is conditional,
so it brings a ledger written by any earlier release to the schema of a fresh install.
"""
from __future__ import annotations
import contextlib
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time

from code_factory.runtime import FactoryError

LEDGER = 'ledger.sqlite3'
IDENT = re.compile(r'[a-z_][a-z0-9_]*')

STEPS = (
    (1, 'baseline', (
        ('sql', '''CREATE TABLE IF NOT EXISTS tickets (
            id TEXT PRIMARY KEY, ticket TEXT NOT NULL, state TEXT NOT NULL,
            branch TEXT, worktree TEXT, base_sha TEXT, head_sha TEXT,
            review_json TEXT, error TEXT, owner_pid INTEGER, owner_host TEXT,
            updated REAL NOT NULL)'''),
        ('sql', 'CREATE TABLE IF NOT EXISTS events (sequence INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT NOT NULL, '
                'state TEXT NOT NULL, at REAL NOT NULL, details TEXT NOT NULL)'),
        ('chain', 'CREATE TABLE IF NOT EXISTS event_chain (sequence INTEGER PRIMARY KEY, prev_hash TEXT NOT NULL, '
                  'hash TEXT NOT NULL, sealed_at REAL NOT NULL, backfilled INTEGER NOT NULL DEFAULT 0)'),
        ('add_column', 'tickets', 'config_hash', 'TEXT'),
        ('add_column', 'tickets', 'checks_json', 'TEXT'),
        ('add_column', 'tickets', 'pr_url', 'TEXT'),
        ('add_column', 'tickets', 'handoff_json', 'TEXT'),
        ('add_column', 'tickets', 'attempts', 'INTEGER NOT NULL DEFAULT 0'),
        ('sql', '''CREATE TABLE IF NOT EXISTS goals (
            id TEXT PRIMARY KEY, goal_json TEXT NOT NULL, state TEXT NOT NULL,
            planner_runs INTEGER NOT NULL DEFAULT 0, last_digest TEXT,
            created REAL NOT NULL, updated REAL NOT NULL)'''),
        ('sql', '''CREATE TABLE IF NOT EXISTS assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT, goal_id TEXT, ticket_id TEXT NOT NULL, head_sha TEXT NOT NULL,
    kind TEXT NOT NULL, name TEXT NOT NULL, path TEXT, source TEXT NOT NULL, status TEXT NOT NULL,
    evidence_sha256 TEXT, at REAL NOT NULL)'''),
        ('sql', '''CREATE TABLE IF NOT EXISTS exploration (
    id INTEGER PRIMARY KEY AUTOINCREMENT, goal_id TEXT, ticket_id TEXT NOT NULL, attempt INTEGER NOT NULL,
    head_sha TEXT, outcome TEXT NOT NULL, verdict TEXT, fingerprint TEXT NOT NULL, summary TEXT NOT NULL,
    evidence_sha256 TEXT, at REAL NOT NULL)'''),
        ('sql', '''CREATE TABLE IF NOT EXISTS proposals (
    id TEXT PRIMARY KEY, goal_id TEXT NOT NULL, run INTEGER NOT NULL, ticket_json TEXT NOT NULL,
    rationale TEXT NOT NULL, derived_from TEXT NOT NULL, state TEXT NOT NULL, reason TEXT,
    decided_by TEXT, note TEXT, created REAL NOT NULL, decided REAL)'''),
        # Created on first use before 0.5.x migrations; empty tables read the same as absent ones.
        ('sql', '''CREATE TABLE IF NOT EXISTS repair_requests (
                ticket_id TEXT NOT NULL, head TEXT NOT NULL, receipt TEXT NOT NULL,
                PRIMARY KEY(ticket_id,head))'''),
        ('sql', '''CREATE TABLE IF NOT EXISTS ticket_controls (
        ticket_id TEXT PRIMARY KEY, reason TEXT, version INTEGER NOT NULL)'''),
        ('sql', '''CREATE TABLE IF NOT EXISTS issue_links (
        ticket_id TEXT PRIMARY KEY, issue_url TEXT NOT NULL UNIQUE,
        github_id INTEGER NOT NULL UNIQUE, snapshot TEXT NOT NULL)'''),
    )),
)

HISTORY = '''CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL, applied REAL NOT NULL)'''


def checksum(version, name, ops):
    data = json.dumps([version, name, [list(op) for op in ops]], ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def check_steps(steps=STEPS):
    """Versions must run 1, 2, 3, ... with unique names and known operations."""
    names = set()
    for index, (version, name, ops) in enumerate(steps, 1):
        if version != index:
            raise ValueError(f'migration versions must be 1..N in order; position {index} has {version}')
        if not name or name in names:
            raise ValueError(f'migration {version} needs a unique name')
        names.add(name)
        for op in ops:
            if op[0] in ('sql', 'chain') and len(op) == 2:
                continue
            if op[0] == 'add_column' and len(op) == 4 and IDENT.fullmatch(op[1]) and IDENT.fullmatch(op[2]):
                continue
            raise ValueError(f'migration {version} has an unknown operation {op[0]!r}')
    return steps


check_steps()
LATEST = STEPS[-1][0]


def _tables(con):
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _applied(con):
    if 'schema_migrations' not in _tables(con):
        return {}
    return {r[0]: (r[1], r[2]) for r in con.execute('SELECT version,name,checksum FROM schema_migrations')}


def status(con, steps=STEPS):
    """Pending steps, after refusing a ledger this code must not change. Reads only."""
    applied = _applied(con)
    stamped = con.execute('PRAGMA user_version').fetchone()[0]
    known = {version: (name, checksum(version, name, ops)) for version, name, ops in steps}
    latest = steps[-1][0] if steps else 0
    unknown = sorted(v for v in applied if v not in known)
    if [v for v in unknown if v < 1] or stamped < 0:
        raise FactoryError(f'Ledger migration history is invalid (user_version {stamped}, applied '
                           f'{sorted(applied)}); see docs/LEDGER_MIGRATIONS.md')
    newer = unknown
    if stamped > latest or newer:
        raise FactoryError(f'Ledger schema version {max([stamped, *newer])} is newer than this factory supports '
                           f'({latest}); use the factory release that wrote it')
    for version, (name, digest) in applied.items():
        if (name, digest) != known[version]:
            raise FactoryError(f'Applied ledger migration {version} ({name}) does not match this code '
                               '(changed after it was applied); restore the matching release, see docs/LEDGER_MIGRATIONS.md')
    top = max(applied, default=0)
    missing = [v for v in range(1, top + 1) if v not in applied]
    if missing or stamped != top:
        raise FactoryError(f'Ledger migration history is incomplete (user_version {stamped}, applied '
                           f'{sorted(applied)}); see docs/LEDGER_MIGRATIONS.md')
    return [step for step in steps if step[0] > top]


def _apply(con, op):
    if op[0] == 'chain':
        tables = _tables(con)
        if 'event_chain' in tables or 'events' not in tables or not con.execute('SELECT 1 FROM events LIMIT 1').fetchone():
            con.execute(op[1])
    elif op[0] == 'sql':
        con.execute(op[1])
    elif op[1] in _tables(con) and op[2] not in {r[1] for r in con.execute(f'PRAGMA table_info({op[1]})')}:
        con.execute(f'ALTER TABLE {op[1]} ADD COLUMN {op[2]} {op[3]}')


def backup(path, version):
    """Copy the ledger next to itself; never overwrite an earlier copy.

    Called while ``migrate`` holds the write lock and before it has changed anything, so a
    second, reading connection copies exactly the committed ledger.
    """
    stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
    target = path.with_name(f'{path.name}.pre-v{version}-{stamp}.bak')
    n = 1
    while target.exists():
        n += 1
        target = path.with_name(f'{path.name}.pre-v{version}-{stamp}-{n}.bak')
    try:
        with contextlib.closing(sqlite3.connect(path)) as source, contextlib.closing(sqlite3.connect(target)) as copy:
            source.backup(copy)
    except BaseException:
        target.unlink(missing_ok=True)  # never leave a partial copy that looks like a backup
        raise
    return target


def migrate(home, steps=STEPS):
    """Bring ``home``'s ledger to the latest schema. Returns the versions applied (often none)."""
    path = Path(home) / LEDGER
    con = sqlite3.connect(path, timeout=30, isolation_level=None)
    try:
        # One read transaction, so the history and user_version come from the same commit: read
        # apart, a migration committing in between looked like an incomplete history.
        con.execute('BEGIN')
        try:
            current = not status(con, steps)
        finally:
            if con.in_transaction:
                con.execute('ROLLBACK')
        if current:
            return []
        con.execute('BEGIN IMMEDIATE')
        try:
            pending = status(con, steps)  # again, under the write lock: another process may have finished
            if pending and _tables(con) - {'sqlite_sequence'}:
                backup(path, pending[0][0])
            con.execute(HISTORY)
            for version, name, ops in pending:
                for op in ops:
                    _apply(con, op)
                con.execute('INSERT INTO schema_migrations(version,name,checksum,applied) VALUES(?,?,?,?)',
                            (version, name, checksum(version, name, ops), time.time()))
                con.execute(f'PRAGMA user_version={int(version)}')
            con.execute('COMMIT')
        except BaseException:
            if con.in_transaction:
                con.execute('ROLLBACK')
            raise
        return [step[0] for step in pending]
    finally:
        con.close()
