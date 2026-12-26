"""Read-only data for the Control Plane: agent roster, human-gate queue, ticket detail.

Everything here is derived from recorded state (ledger, committed config, retained
logs, Git objects and the autopilot journal). Nothing is estimated or invented:
data the factory does not record is reported as not instrumented. No function in
this module changes a ticket, a file or a ref.
"""
from __future__ import annotations

from code_factory.api.common import (  # noqa: F401 - moved; reachable as control_plane_api.<name>
    SHA, TAIL, DIFF_LIMIT, NOT_INSTRUMENTED, _ledger, _config, _rows, _kind, _route, _reviewer_key, _lock_live, _in_flight_owned, _review_lenses, _journal, _git, _tail, _table, _records, _short, _decode,
)
from code_factory.api.agents import (  # noqa: F401 - moved; reachable as control_plane_api.<name>
    _planner_runs, roster, _memory, memory,
)
from code_factory.api.tickets import (  # noqa: F401 - moved; reachable as control_plane_api.<name>
    commands, currency, _ticket_errors, ROW_ID, DERIVED_COLUMNS, _derived, ticket_detail,
)
from code_factory.api.queue import (  # noqa: F401 - moved; reachable as control_plane_api.<name>
    CATEGORY, PRIORITY, queue,
)
from code_factory.api.goals import (  # noqa: F401 - moved; reachable as control_plane_api.<name>
    _goal_tickets, _goal_proposals, GOAL_ACTIONS, _decision, goal_detail, goals,
)
from code_factory.api.graph import (  # noqa: F401 - moved; reachable as control_plane_api.<name>
    PHASE, _layers, graph,
)
from code_factory.api.floor import (  # noqa: F401 - moved; reachable as control_plane_api.<name>
    SUCCESS, TO_HUMAN, FAILURE, _median, WINDOWS, floor,
)
from code_factory.api.audit import (  # noqa: F401 - moved; reachable as control_plane_api.<name>
    HUMAN_ACTIONS, BIG_FIELDS, _describe, _audit_rows, _integrity, audit_event, audit,
)
from code_factory.api.worktrees import (  # noqa: F401 - moved; reachable as control_plane_api.<name>
    worktrees,
)
from code_factory.api.runs import (  # noqa: F401 - moved; reachable as control_plane_api.<name>
    RUN_FILE, RUN_DIR, LOG_TAIL, _role_of, _result_summary, runs, run_log, _invocations,
)


# ---- Ledger & audit -------------------------------------------------------


# ---- Agents & sandboxes ---------------------------------------------------


