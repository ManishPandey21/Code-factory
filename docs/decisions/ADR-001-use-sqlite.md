# ADR 001: One local SQLite ledger with a hash chain

**Status:** Accepted · **Recorded:** 2026-12-25

## Context

The factory has to remember every ticket, every state change and every piece of evidence
across runs, crashes and restarts, on a single operator's machine. Its records are also its
audit trail: a person deciding whether to merge must be able to trust that the history was
not edited afterwards. The factory runs with the Python standard library only.

## Decision

- All state lives in one SQLite file, `<home>/ledger.sqlite3`, through `records.py`. SQLite
  ships with Python, needs no server, and gives transactions and locking on one machine.
- Every recorded event is sealed into a hash chain (`ledger_chain.py`, table `event_chain`).
  `factory.py ledger-verify` recomputes it and reports a gap, a reordering or an edited event.
- The schema is versioned by numbered steps in `migrations.py`. Applied steps are recorded in
  `schema_migrations`, which sits outside the hash chain, so a migration never changes what
  `ledger-verify` reports. Pending steps run in one transaction, after a backup copy of an
  existing ledger. The factory refuses a ledger newer than its code, or one whose applied steps changed.
- Readers (the console, `dashboard`, `ledger-verify`) open the ledger read-only and never
  migrate it.

## Consequences

- One machine owns a ledger. Sharing one between hosts, or running the factory as a hosted
  service, would need a different store. That is out of scope.
- The hash chain detects an edited, removed or reordered event. Someone who can write the file
  could still rewrite every hash or cut off the newest events; saving the chain head elsewhere
  and checking it with `ledger-verify --expect SEQUENCE:HASH` catches that (`docs/LEDGER.md`).
  It says nothing about events that were never recorded.
- Schema changes are new numbered steps. A released step is never edited: its checksum is
  pinned in `tests/test_migrations.py`. See `docs/LEDGER_MIGRATIONS.md`.

## Alternatives considered

- **A database server (PostgreSQL and similar):** more to install and run, for a single-user tool.
- **Plain JSON files:** no transactions, so a crash mid-write could leave state half updated.
- **Migration records inside the hash chain:** rejected, because a migration would then change
  the chain and the result of `ledger-verify` for existing ledgers.
