# Ledger schema migrations

`ledger.sqlite3` carries a schema version. Every command that writes the ledger first runs
`migrations.migrate` (through `records.initialize_db`), which brings the schema up to date or
refuses to touch it. `migrations.py` is the only place that defines the ledger's tables.

## What is recorded

| Where | What |
|---|---|
| `PRAGMA user_version` | The latest applied version (0 for a ledger from before migrations) |
| `schema_migrations` | One row per applied step: `version`, `name`, `checksum` (SHA-256 of the version, name and operations), `applied` (Unix time) |

`schema_migrations` is outside the event hash chain. Migrating never adds, changes or removes an
event, a chain entry, a sequence number or a ticket row, so `ledger-verify` reports the same
result, and a saved anchor still matches, before and after.

Step 1, `baseline`, is the schema as it stood before migrations, including `repair_requests`,
`ticket_controls` and `issue_links`, which used to be created on first use. Every operation in it
is conditional, so a ledger written by 0.4.x, 0.5.x or later converges to the schema of a fresh
install. One exception keeps verification unchanged: in a ledger from before the hash chain
(events, but no `event_chain` table), the chain table is created by the next recorded event,
which seals the existing events, exactly as before. Until then `ledger-verify` reports it
`unsealed`.

## Safety rules

- **One writer at a time.** Pending steps run inside one `BEGIN IMMEDIATE` transaction, so a second
  process waits (up to 30 s), then finds nothing to do.
- **All or nothing.** If any step fails, the whole transaction rolls back: the version, the
  history table and every table stay as they were.
- **Idempotent.** On an up-to-date ledger `migrate` only reads, and writes nothing.
- **Refusals.** `migrate` stops with an error, writing nothing, when:
  - the ledger's version, or a version in `schema_migrations`, is newer than the code knows
    (an older factory release opened a ledger written by a newer one)
  - an applied step's name or checksum differs from the code (the step was edited after release)
  - the history has gaps, or disagrees with `user_version`
- **Readers never migrate.** The console, `dashboard`, `events` and `ledger-verify` open the
  ledger read-only. On a ledger that is behind, they show what they show today: a missing table
  reads the same as an empty one.
- **Backups.** Before applying a step to a ledger that already has tables, `migrate` copies it
  with SQLite's backup API to `ledger.sqlite3.pre-v<N>-<UTC time>.bak` in the same directory.
  The copy is taken under the write lock, before any change. Earlier copies are never
  overwritten. Delete old copies when you no longer need them.

## Recovery

| Symptom | What to do |
|---|---|
| "Ledger schema version N is newer than this factory supports" | Run the factory release that wrote the ledger (or a later one). Don't edit `user_version` by hand. |
| "Applied ledger migration N (...) does not match this code" | The code's step N differs from the one that ran. Check out the release that applied it. If the code was changed by mistake, restore that step. |
| "Ledger migration history is incomplete" | `schema_migrations` or `user_version` was edited. Restore the latest `ledger.sqlite3.pre-v*.bak`, or ask for help before editing the table. |
| A migration failed with an SQLite error | Nothing changed, because the transaction rolled back. Fix the cause (disk full, permissions) and run the command again. |
| You need the ledger as it was before an upgrade | Restore from backup (below). |

To restore from a backup:

1. Stop every factory process, including `autopilot` and `dashboard`, and check that none is
   still running (`coordinator.lock`, `autopilot.lock` and `recovery.lock` in the factory home
   name the process that holds them).
2. Keep the current file: `mv ledger.sqlite3 ledger.sqlite3.failed`.
3. Copy the backup into place: `cp ledger.sqlite3.pre-v1-<time>.bak ledger.sqlite3`.
4. Run `factory.py ledger-verify --repo R` (add `--expect SEQ:HASH` if you saved an anchor). It
   must report `ok: true`.
5. Use the factory release that matches the restored version. A newer release upgrades the
   ledger again the next time it writes, and takes a new backup first.

Events recorded after the backup was taken are not in it. Compare `ledger.sqlite3.failed` with
`factory.py events` before you discard it.

## Adding a step

Append `(N + 1, 'short_name', (operations...))` to `migrations.STEPS`. Never edit or remove a
released step: its checksum is checked on every ledger it has touched, and
`tests/test_migrations.py` pins step 1's. Don't assume `event_chain` exists: a ledger from before
the hash chain has none until its next recorded event. Add a test that upgrades
the previous release's fixture in `tests/fixtures/` and checks rows and `ledger-verify` stay
the same. `tests/test_migrations.py` shows how.
