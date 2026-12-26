"""The ticket lifecycle in one place: which state may follow which (architecture review 4.7).

Every write of tickets.state goes through check(), so a caller cannot move a ticket along a path
the factory never takes, for example MERGED -> PENDING or REJECTED -> READY. The table below
lists the paths the existing commands take; it adds no new one.

    PENDING --run--> RUNNING --> REVIEWING --> READY | AWAITING_HUMAN | BLOCKED
    AWAITING_HUMAN --approve / policy-approve--> READY
    BLOCKED --retry--> PENDING          READY | AWAITING_HUMAN --refresh--> PENDING
    BLOCKED | READY | AWAITING_HUMAN --repair--> RUNNING
    inactive unmerged --reject / supersede--> REJECTED
    a merged head --reconcile--> MERGED; lost ancestry restores the state it was merged from

Guards that depend on more than the state (candidate SHA, risk digest, attempt budget, holds,
committed configuration) stay with the commands that check them.
"""
from code_factory.runtime import FactoryError

STATES = ('PENDING', 'RUNNING', 'REVIEWING', 'READY', 'AWAITING_HUMAN', 'BLOCKED', 'MERGED', 'REJECTED')

TRANSITIONS = {
    # BLOCKED: execute_ticket's failure handler, including a failure before RUNNING is written.
    'PENDING': {'RUNNING', 'BLOCKED', 'REJECTED'},
    # BLOCKED: build failure, interrupt (runtime.interrupt) or `recover` of a stale owner.
    'RUNNING': {'REVIEWING', 'BLOCKED'},
    'REVIEWING': {'READY', 'AWAITING_HUMAN', 'BLOCKED'},
    # READY -> READY: publish records the draft PR, or a transient publication error.
    'READY': {'READY', 'RUNNING', 'PENDING', 'BLOCKED', 'REJECTED', 'MERGED'},
    'AWAITING_HUMAN': {'READY', 'RUNNING', 'PENDING', 'BLOCKED', 'REJECTED', 'MERGED'},
    # BLOCKED -> BLOCKED: a repair that fails before its new attempt starts.
    'BLOCKED': {'PENDING', 'RUNNING', 'BLOCKED', 'REJECTED', 'MERGED'},
    # Lost ancestry (a reverted or rewritten base) restores the state recorded at the merge.
    'MERGED': {'READY', 'AWAITING_HUMAN', 'BLOCKED'},
    # Superseding an already REJECTED ticket records the supersession and keeps it REJECTED.
    'REJECTED': {'REJECTED'},
}


def allowed(current, target):
    return target in TRANSITIONS.get(current, ())


def check(ticket_id, current, target):
    """Raise unless `current` -> `target` is a path the factory takes."""
    if target not in STATES:
        raise FactoryError(f'Unknown ticket state {target!r}')
    if not allowed(current, target):
        raise FactoryError(f'Ticket {ticket_id} cannot move from {current} to {target}')
