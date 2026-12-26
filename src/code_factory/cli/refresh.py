"""Withdrawing a stale candidate so it is rebuilt on the current base."""
from __future__ import annotations
import json
import subprocess
from code_factory.ticket_controls import require_unheld

from code_factory.runtime import UNRECORDED_MERGE, FactoryError, attempt_limit, require_clean_base, require_committed_config
from code_factory.records import connect, update
from code_factory.evidence import candidate_currency


REFRESH_REFUSALS = {
    'PENDING': 'it has no candidate yet; run builds it',
    'RUNNING': 'it is in flight; wait for it, or recover it if its process is gone',
    'REVIEWING': 'it is in flight; wait for it, or recover it if its process is gone',
    'BLOCKED': 'use retry once you have diagnosed the error',
    'MERGED': 'its candidate is already merged into the base',
    'REJECTED': 'add a superseding ticket instead',
}


def refresh(repo, home, c, ticket_id):
    """Move a stale, unmerged READY/AWAITING_HUMAN candidate without a draft PR back to PENDING (finding 03, D2).

    The caller holds the coordinator lock. The rebuild spends no attempt only when the base moved
    (records.refreshed); otherwise it spends one and is refused at the limit. Refused while the configuration
    is not committed, so a config refusal is never mistaken for stale evidence."""
    base = clean_base(repo, c, True)
    with connect(home) as con:
        require_unheld(con, ticket_id)
        row = con.execute('SELECT * FROM tickets WHERE id=?', (ticket_id,)).fetchone()
    if row is None:
        raise FactoryError('Unknown ticket: ' + ticket_id)
    state, head = row['state'], row['head_sha']
    if state not in ('READY', 'AWAITING_HUMAN'):
        raise FactoryError(f'Refresh applies only to READY or AWAITING_HUMAN candidates; {ticket_id} is {state}: '
                           + REFRESH_REFUSALS.get(state, 'nothing to refresh'))
    if row['pr_url']:
        # A rebuilt head belongs to no open PR, and a merge of the old draft could then never be recorded.
        # Closing the PR does not clear pr_url, so name the two ways out that work.
        raise FactoryError(f'{ticket_id} has a draft PR ({row["pr_url"]}); refresh would orphan it. If you merge it, '
                           f'reconcile --execute records the merge; otherwise close it, then '
                           f'reject --ticket {ticket_id} --expect-head {head or "none"} --reason TEXT and add a superseding ticket')
    if head:
        merged = subprocess.run(['git', '-C', str(repo), 'merge-base', '--is-ancestor', head, base],
                                capture_output=True, timeout=60).returncode
        if merged == 0:
            raise FactoryError(UNRECORDED_MERGE + '; run factory.py reconcile --execute to record it')
        if merged != 1:
            raise FactoryError('Cannot verify candidate ancestry')
    current, reason = candidate_currency(repo, c, dict(row))
    if current:
        raise FactoryError('Candidate evidence is still current on base ' + base + '; publish or approve it '
                           'instead of rebuilding (status shows verification_current)')

    def unchanged(con):
        now = con.execute('SELECT state, head_sha FROM tickets WHERE id=?', (ticket_id,)).fetchone()
        if now is None or (now['state'], now['head_sha']) != (state, head):
            raise FactoryError('The ticket changed while refreshing; check status and try again')

    # Only a moved base makes the rebuild free; any other cause (a touched worktree, edited evidence)
    # spends an attempt like a retry, so refreshing cannot bypass the attempt budget. At the limit it is
    # refused here, as retry is: a PENDING ticket at the limit would make every later run --execute refuse.
    free = row['base_sha'] != base
    if not free and row['attempts'] >= attempt_limit(c):
        raise FactoryError('Maximum attempt budget reached; a replacement inherits this history. Reject it '
                           f'(reject --ticket {ticket_id} --expect-head {head or "none"} --reason "..."), '
                           'then add a superseding ticket')
    # As a new attempt starts: the stale candidate's head, review, checks and handoff no longer describe it.
    # Branch, worktree and evidence files stay on disk; the event keeps the head that was dropped.
    update(home, ticket_id, 'PENDING', guard=unchanged, head_sha=None, review_json=None, checks_json=None,
           handoff_json=None, error=None,
           details={'action': 'refresh', 'reason': reason, 'from': state, 'head': head, 'base': base,
                    'free': free})
    note = ('the base moved since this candidate was built, so its rebuild spends no attempt' if free else
            'the base has not moved, so the rebuild spends an attempt like a retry')
    print(json.dumps({'id': ticket_id, 'state': 'PENDING', 'reason': reason, 'free': free, 'note': note,
                      'attempts_used': row['attempts'], 'maximum_attempts': attempt_limit(c)}))
    return 0


def clean_base(repo, c, execute):
    base = require_clean_base(repo, c)
    if execute:
        require_committed_config(repo, c, base)
    return base
