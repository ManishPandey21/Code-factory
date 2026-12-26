"""Recording merges by ancestry, and undoing a merge whose ancestry was lost."""
from __future__ import annotations
import json
from pathlib import Path
import subprocess
import time
from code_factory import ticket_states

from code_factory.runtime import FactoryError
from code_factory.records import record
from code_factory.knowledge import assets_merged, set_asset_status


ANCESTRY_LOST = 'Merge ancestry lost; reconcile before retry'


RESTORABLE = ('BLOCKED', 'AWAITING_HUMAN', 'READY')


def merged_from(con, ticket_id):
    """The state a ticket had when ancestry last recorded it MERGED; None for a legacy event without it."""
    for e in con.execute("SELECT details FROM events WHERE ticket_id=? AND state='MERGED' ORDER BY sequence DESC",
                         (ticket_id,)):
        details = json.loads(e['details'])
        if isinstance(details, dict) and details.get('action') == 'ancestry':
            previous = details.get('previous')
            return previous if previous in RESTORABLE else None
    return None


def reconcile_ancestry(con, repo: Path, base: str, rows: list, execute: bool) -> list[dict]:
    """Recognize manual merges by exact candidate ancestry, and undo them when the base loses the head.

    `rows` are updated in place. Each change is {'ticket', 'from', 'to', 'previous'}: on a merge `previous` is
    the state being left; on lost ancestry it is the state recorded at the merge (None for a legacy ledger,
    which restores BLOCKED rather than guess). Writes to the ledger only when `execute`."""
    changes = []
    for row in rows:
        # A merged head is merged even if review had already blocked it.
        # Do not rewrite an unmerged BLOCKED ticket back to READY.
        if row['state'] not in ('READY', 'AWAITING_HUMAN', 'BLOCKED', 'MERGED') or not row['head_sha']:
            continue
        p = subprocess.run(['git', '-C', str(repo), 'merge-base', '--is-ancestor', row['head_sha'], base], capture_output=True)
        if p.returncode not in (0, 1):
            raise FactoryError('Cannot verify dependency ancestry')
        if p.returncode == 0 and row['state'] != 'MERGED':
            previous, row['state'] = row['state'], 'MERGED'
            changes.append({'ticket': row['id'], 'from': previous, 'to': 'MERGED', 'previous': previous})
            if execute:
                ticket_states.check(row['id'], previous, 'MERGED')
                con.execute('UPDATE tickets SET state=?,updated=? WHERE id=?', ('MERGED', time.time(), row['id']))
                record(con, row['id'], 'MERGED', {'action': 'ancestry', 'base': base, 'previous': previous})
                assets_merged(con, repo, row)
        elif p.returncode == 1 and row['state'] == 'MERGED':
            previous = merged_from(con, row['id'])
            restored = previous or 'BLOCKED'
            row['state'] = restored
            changes.append({'ticket': row['id'], 'from': 'MERGED', 'to': restored, 'previous': previous})
            if not execute:
                continue
            ticket_states.check(row['id'], 'MERGED', restored)
            details = {'action': 'ancestry', 'base': base, 'from': 'MERGED'}
            if previous is None:
                # Review, checks and head stay as they were; only the error says why it stopped.
                row['error'] = details['error'] = ANCESTRY_LOST
                con.execute('UPDATE tickets SET state=?,error=?,updated=? WHERE id=?',
                            (restored, ANCESTRY_LOST, time.time(), row['id']))
            else:
                con.execute('UPDATE tickets SET state=?,updated=? WHERE id=?', (restored, time.time(), row['id']))
            record(con, row['id'], restored, details)
            # Like any move to BLOCKED, the head's rows stay candidates: only a new attempt or a reject
            # withdraws them, and a later merge of the same head promotes them again.
            set_asset_status(con, row['id'], 'candidate', head_sha=row['head_sha'])
    return changes
