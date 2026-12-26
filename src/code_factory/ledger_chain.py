"""Hash chain over ledger events: an edited, deleted or inserted event breaks it.

Each event gets a row in ``event_chain`` holding the hash of the previous
event and its own hash:

    hash = sha256(json([prev_hash, sequence, ticket_id, state, at, details]))

``details`` is the exact stored text, so the chain covers what readers see.
``seal`` runs inside the same transaction that inserts the event, after the
INSERT has taken SQLite's write lock, so concurrent writers cannot interleave
hashes. Events written before the chain existed are sealed, in order, the
first time a new event is recorded; they are marked ``backfilled`` because the
chain vouches only for their content at that moment, not at the time written.

``verify`` reports a status: ``sealed``, ``broken``, ``empty`` (no events yet)
or ``unsealed`` (a ledger from before the chain, not written since). An
unsealed ledger is not an error, but it is not protected either: dropping the
``event_chain`` table also makes a ledger look unsealed, so the dashboard shows
that state as a warning, not as passing.

A chain stored next to the data it protects cannot stop someone who rewrites
every later hash as well. Save the head (``factory.py ledger-verify``) outside
the ledger and pass it back with ``--expect SEQUENCE:HASH`` to rule that out.
"""
from __future__ import annotations
import hashlib
import json
import re
import sqlite3
import time

GENESIS = '0' * 64
SCHEMA = ('CREATE TABLE IF NOT EXISTS event_chain (sequence INTEGER PRIMARY KEY, prev_hash TEXT NOT NULL, '
          'hash TEXT NOT NULL, sealed_at REAL NOT NULL, backfilled INTEGER NOT NULL DEFAULT 0)')
ANCHOR = re.compile(r'([1-9][0-9]*):([0-9a-f]{64})')


def event_hash(prev_hash, sequence, ticket_id, state, at, details):
    payload = json.dumps([prev_hash, sequence, ticket_id, state, at, details], ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def seal(con, sequence):
    """Chain every unsealed event up to ``sequence``. Call after inserting it, in the same transaction."""
    con.execute(SCHEMA)
    tip = con.execute('SELECT sequence, hash FROM event_chain ORDER BY sequence DESC LIMIT 1').fetchone()
    tip_sequence, prev = (tip[0], tip[1]) if tip else (0, GENESIS)
    now = time.time()
    for seq, ticket_id, state, at, details in con.execute(
            'SELECT sequence, ticket_id, state, at, details FROM events WHERE sequence > ? AND sequence <= ? '
            'ORDER BY sequence', (tip_sequence, sequence)).fetchall():
        digest = event_hash(prev, seq, ticket_id, state, at, details)
        con.execute('INSERT INTO event_chain(sequence, prev_hash, hash, sealed_at, backfilled) VALUES(?,?,?,?,?)',
                    (seq, prev, digest, now, int(seq != sequence)))
        prev = digest


def parse_anchor(text):
    match = ANCHOR.fullmatch((text or '').strip())
    if not match:
        raise ValueError('anchor must be SEQUENCE:HASH, e.g. 42:<64 hex characters>')
    return int(match[1]), match[2]


def verify(con, expect=None):
    """Recompute the chain. Read-only; works on a ``mode=ro`` connection."""
    has_chain = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='event_chain'").fetchone()
    events = con.execute('SELECT sequence, ticket_id, state, at, details FROM events ORDER BY sequence').fetchall()
    chain = {}
    if has_chain:
        chain = {r[0]: (r[1], r[2], r[4]) for r in
                 con.execute('SELECT sequence, prev_hash, hash, sealed_at, backfilled FROM event_chain')}
    problems, prev, head, backfilled, unsealed = [], GENESIS, None, 0, []
    for seq, ticket_id, state, at, details in events:
        link = chain.pop(seq, None)
        if link is None:
            unsealed.append(seq)
            continue
        stored_prev, stored_hash, was_backfilled = link
        if unsealed:
            problems.append(f'event #{unsealed[0]} has no chain entry but later events do')
            unsealed = []
        if stored_prev != prev:
            problems.append(f'chain broken before #{seq}: an earlier event was deleted, inserted or re-hashed')
        if event_hash(stored_prev, seq, ticket_id, state, at, details) != stored_hash:
            problems.append(f'event #{seq} was edited after it was sealed')
        prev, head = stored_hash, (seq, stored_hash)
        backfilled += bool(was_backfilled)
    if unsealed and head:
        problems.append(f'{len(unsealed)} newest event(s) from #{unsealed[0]} have no chain entry: written outside the factory')
    for seq in sorted(chain):
        problems.append(f'chain entry #{seq} has no event: the event was deleted')
    if head:
        status = 'broken' if problems else 'sealed'
    elif not events:
        status = 'empty'  # nothing to protect yet
    elif not has_chain:
        status = 'unsealed'  # a ledger from before the chain; the next recorded event seals it
    else:
        # A ledger created with the chain (init makes the table) never holds events without entries.
        status = 'broken'
        problems.append('events exist but no chain entry does: the chain was emptied')
    result = {'ok': status != 'broken', 'status': status, 'chained': bool(has_chain), 'events': len(events),
              'sealed': len(events) - len(unsealed), 'backfilled': backfilled, 'unsealed_tail': unsealed,
              'head': {'sequence': head[0], 'hash': head[1]} if head else None, 'problems': problems[:20]}
    if expect is not None:
        sequence, digest = expect
        row = con.execute('SELECT hash FROM event_chain WHERE sequence=?', (sequence,)).fetchone() if has_chain else None
        matched = bool(row) and row[0] == digest
        result['anchor'] = {'sequence': sequence, 'matched': matched}
        if not matched:
            result['ok'] = False
            result['problems'].append(f'saved anchor #{sequence} does not match: the ledger was rewritten or truncated'
                                      if row or (head and sequence <= head[0]) else
                                      f'saved anchor #{sequence} is past the chain head: events were removed')
    return result


def verify_file(path, expect=None):
    con = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
    try:
        con.execute('BEGIN')
        return verify(con, expect)
    finally:
        con.close()


def publication_anchor(ledger_path):
    """The chain head to record outside the ledger when publishing.

    Returns {'status', 'sequence', 'hash'} (sequence/hash are None while the
    ledger is unsealed). Raises ValueError when the chain is broken: evidence
    from a tampered ledger must not leave the machine.
    """
    result = verify_file(ledger_path)
    if result['status'] == 'broken':
        raise ValueError('Ledger hash chain is broken (' + '; '.join(result['problems'][:3]) +
                         '); run factory.py ledger-verify and investigate before publishing')
    head = result['head'] or {}
    return {'status': result['status'], 'sequence': head.get('sequence'), 'hash': head.get('hash')}


def anchor_text(anchor):
    """Markdown for a PR body: the head and the command that checks it later."""
    if not anchor.get('hash'):
        return ('Ledger anchor: not available. The local ledger predates the hash chain and was not sealed '
                'when this draft was created.\n')
    pair = f"{anchor['sequence']}:{anchor['hash']}"
    return ('Ledger anchor (hash-chain head when this draft was created): `' + pair + '`\n\n'
            'Check that the local ledger still holds this history:\n\n'
            '    python3 factory.py ledger-verify --repo PATH --expect ' + pair + '\n')
