# Ticket schema

A ticket is one JSON object. `factory.py add --repo PATH --ticket FILE` validates
it and records it as `PENDING`. Worked examples:
[DEMO-001](../examples/DEMO-001.json) and [DEMO-002](../examples/DEMO-002.json).

## Required fields

| Field | Type | Rule |
|---|---|---|
| `id` | string | 1–64 letters, digits, `_` or `-`, starting with a letter or digit. An existing ID is never overwritten. |
| `title` | string | Nonempty. |
| `description` | string | Nonempty. What to build and what not to touch. |
| `acceptance` | list of strings | At least one criterion. Every criterion is reviewed and must map to a named passing test. |
| `paths` | list of strings | At least one. Literal relative files or directories with forward slashes. Globs (`*?[`), `..`, absolute paths, backslashes, control characters, duplicates and protected paths are rejected. Must cover the ticket's tests as well as its implementation. |
| `depends_on` | list of ticket IDs | May be empty. Each dependency must already be added; cycles and self-dependency are rejected. |
| `role` | string | `backend`, `frontend` or `critical`. |
| `spec` | object | Exactly the four sections below. |

## `spec`

`spec` has exactly the keys `ui`, `api`, `data` and `cross_cutting`. Each is one of:

- `{"impact": "...", "acceptance": ["...", ...]}`: the layer is affected, with its own criteria; or
- `{"not_applicable": "reason"}`: the layer is not affected, with a justification.

At least one section must describe an impact. Reviewers see the criteria in order:
top-level `acceptance` first, then `ui`, `api`, `data`, `cross_cutting`. That
zero-based order is what `acceptance_tests` mappings refer to (see
[named evidence](NAMED_EVIDENCE.md#named-reports-and-acceptance-references)).

## Optional fields

| Field | Type | Meaning |
|---|---|---|
| `complexity` | `routine` (default) or `complex` | Picks the builder route when `builder_*` routes are configured. See [models and agents](MODELS_AND_AGENTS.md). |
| `supersedes` | list of ticket IDs | Replaces PENDING, BLOCKED or REJECTED tickets; their attempt count carries over. Required when a new ticket covers exactly the same paths as one that has already used attempts. |
| `goal` | goal ID | Links the ticket to an open goal whose paths cover it. See [autopilot](AUTOPILOT.md#goals-and-the-planner). |

## Scheduling rules

- Tickets with no unmerged dependency and no path overlap run together, up to `run --limit` (default 2, capped by `max_parallel` in config).
- A ticket waits while its paths overlap another ticket in the batch, or a READY or AWAITING_HUMAN candidate that has not been merged or rejected.
- A dependency counts as merged only when its exact candidate commit is an ancestor of the current base. Squash and rebase merges change identity: reconcile them with a new reviewed ticket, never by editing the ledger.
- `reconcile --execute` (also run by `run --execute` and by every executed autopilot round) records a READY, AWAITING_HUMAN or BLOCKED ticket whose head is in the base as MERGED. Its ledger event is `{"action": "ancestry", "base": SHA, "previous": STATE}`, where `previous` is the state the ticket left. If the head later leaves the base, the ticket goes back to that state with its review, checks and head unchanged; an older event without `previous` puts it in BLOCKED instead (see [recovery](RECOVERY.md#merges-recognized-by-ancestry)).
- The coordinator still has to judge semantic dependencies that paths cannot show (a shared migration, auth change or generated interface).

## Adding safely

- `add --idempotent` replays an identical submission after a lost response; different content with the same ID is refused.
- `hold` and `release` pause and resume inactive tickets. See [ticket controls](TICKET_CONTROLS.md).
- `intake` and `link-issue` keep GitHub Issue provenance. See [issue intake](ISSUE_INTAKE.md).
