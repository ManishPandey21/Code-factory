"""Shared helpers of the read-only Control Plane API: ledger access, committed config, Git and log reads."""
from __future__ import annotations
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess

from code_factory.ticket_controls import control


SHA = re.compile(r'[0-9a-f]{40}')


TAIL = 6000


DIFF_LIMIT = 300_000


NOT_INSTRUMENTED = ['llm_tokens_and_cost', 'sandbox_cpu_ram', 'per_tool_call_trace']


@contextmanager
def _ledger(home):
    con = sqlite3.connect((Path(home) / 'ledger.sqlite3').resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        yield con
    finally:
        con.close()


def _config(repo):
    if repo is None:
        return None
    try:
        from code_factory.runtime import config
        return config(Path(repo))
    except Exception:  # noqa: BLE001 - a broken config must not hide recorded history
        return None


def _rows(con):
    rows = []
    for r in con.execute('SELECT * FROM tickets ORDER BY updated DESC,id'):
        row = dict(r)
        row.update(control(con, row['id']))
        row['ticket'] = json.loads(row['ticket'])
        row['review_json'] = json.loads(row['review_json']) if row['review_json'] else None
        rows.append(row)
    return rows


def _kind(key):
    if key in ('risk_assessor', 'planner'):
        return key
    if key.startswith('reviewer'):
        return 'reviewer'
    return 'builder'


def _route(spec):
    argv = spec.get('argv') or ['?']
    return {'provider': spec.get('provider') or Path(str(argv[0])).name,
            'model': spec.get('model') or None, 'effort': spec.get('effort')}


def _reviewer_key(commands, ticket, lens):
    if ticket.get('role') == 'critical' and 'reviewer_' + lens + '_critical' in commands:
        return 'reviewer_' + lens + '_critical'
    return 'reviewer_' + lens if 'reviewer_' + lens in commands else 'reviewer'


def _lock_live(home, name):
    """A lock file whose recorded owner is a running process on this host."""
    import socket
    from code_factory.runtime import alive
    try:
        owner = json.loads((Path(home) / name).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return (Path(home) / name).exists()  # present but unreadable: being written, so treat it as live
    if not isinstance(owner, dict):
        return True
    if owner.get('host') not in (None, socket.gethostname()):
        return True  # another host's process cannot be probed from here
    return alive(owner.get('pid'))


def _in_flight_owned(home):
    """True while a live factory or autopilot process owns RUNNING/REVIEWING tickets."""
    return _lock_live(home, 'coordinator.lock') or _lock_live(home, 'autopilot.lock')


def _review_lenses(repo, c, row):
    """Lenses that review (or reviewed) this ticket: recorded ones, else what the policy selects for its diff."""
    recorded = (row['review_json'] or {}).get('lenses')
    if recorded:
        return list(recorded)
    if row['state'] != 'REVIEWING' or c is None:
        return []
    from code_factory import review_policy
    head, files = row['head_sha'], []
    if repo is not None and head and SHA.fullmatch(head):
        files = _git(repo, 'diff', '--no-renames', '--name-only', head + '^', head).split()
    if not files:
        files = list(row['ticket'].get('paths', []))
    try:
        return review_policy.lenses(c.get('review_policy', {}), files)
    except Exception:  # noqa: BLE001 - an invalid policy shows no lenses rather than failing the view
        return []


def _journal(home, ticket=None, limit=40):
    path = Path(home) / 'autopilot' / 'journal.jsonl'
    if not path.is_file():
        return []
    events = []
    for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if ticket is None or ticket in str(event.get('ticket', '')).split(','):
            events.append(event)
    return events[-limit:]


def _git(repo, *args):
    p = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=30)
    return p.stdout if p.returncode == 0 else ''


def _tail(path):
    """The last TAIL characters of a text file, reading at most 4*TAIL bytes from its end (review 4.8).

    UTF-8 needs at most four bytes a character, so the bounded read still holds TAIL characters;
    a character cut at the read's start decodes as a replacement that the final slice drops.
    """
    try:
        with path.open('rb') as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - 4 * TAIL))
            data = handle.read().decode('utf-8', errors='replace')
    except OSError:
        return None
    # Universal newlines, as read_text gave before.
    return data.replace('\r\n', '\n').replace('\r', '\n')[-TAIL:]


def _table(con, name):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _records(con, table, column, value):
    """Rows of an optional table for one ticket or goal; an old ledger without the table has none."""
    if not _table(con, table):
        return []
    return [dict(r) for r in con.execute(f'SELECT * FROM {table} WHERE {column}=? ORDER BY id', (value,))]


def _short(sha):
    return sha[:10] if isinstance(sha, str) and SHA.fullmatch(sha) else sha


def _decode(value):
    try:
        return json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return None
