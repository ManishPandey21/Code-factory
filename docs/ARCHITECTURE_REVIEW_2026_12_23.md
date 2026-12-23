# Architecture review of 23 December 2026 and its remediation

An external architecture and code review ("Code Factory — Repository Architecture and
Code Review", dated 22 December 2026) was run read-only against `main` at `4dfd93d`.
Each finding was checked against `main` at `9580e6f` (after PR #21 and PR #26 had
merged), and the verdicts below come from that check, not from the review's wording.

This record does not change the conclusion of [AUDIT.md](AUDIT.md): the toolkit is
still not certified for unattended production use.

## Valid findings fixed here

| # | Finding | Check | Fix | Proof |
|---|---|---|---|---|
| 4.4 | The autopilot time budget is not a hard limit | Confirmed. `Autopilot.factory()` ran each child `factory.py` step with `subprocess.run()` and no timeout. `budget_left()` only refused to *start* an agent step when less than one `timeout_seconds` was left, but one `run` step runs builders, tests, cold reviews and risk review in sequence, so it could overrun the budget several times over. Non-agent steps (`reconcile`, `publish`) had no bound at all | One monotonic deadline for the run. Each step gets only the time left, and no step starts after the deadline. On expiry the child gets SIGTERM (CTRL_BREAK on Windows, which `factory.py` now also handles), so `runtime.interrupt` kills the agents it owns, records the ticket BLOCKED and releases the lock; after 30 s the child's process group is killed. The journal records a `timeout` event, memory marks the step `interrupted at the run deadline`, and the run stops with `time budget expired during <step>` while still listing the inbox. Read-only calls have their own 300 s bound. On Windows the stop signal reaches a blocked controller late, so it may be killed at the end of the grace without unwinding, leaving a RUNNING ticket for `recover` | `tests/test_autopilot_deadline.py` (hanging child, child that ignores SIGTERM, no start after the deadline, journal and memory, own process group); `test_autopilot_deadline_interrupts_a_run_and_the_ticket_is_blocked` (`tests/test_regressions_v031.py`): a real `run` with a hanging builder is stopped at the deadline, the builder dies, the lock is released and the ticket is BLOCKED |
| 4.7 | No central ticket state machine | Confirmed. `records.update()` wrote any target state, and five more places wrote `tickets.state` with raw SQL (reconcile's merge and lost-ancestry restore, `recover`, `retry`, supersede). Each command checked its own preconditions, but nothing stopped a new caller from making a move like `MERGED -> PENDING` | `ticket_states.py` holds one transition table, drawn from the paths the existing commands take (none added). `records.update()` checks the move inside its transaction before writing, and every raw state write calls `ticket_states.check` first. Guards that need more than the state (candidate SHA, risk digest, attempt budget, holds, committed configuration) stay with their commands | `tests/test_ticket_states.py` (illegal moves refused and nothing written; a static check that every raw `UPDATE tickets SET state` is preceded by a check); the full suite runs unchanged on top of the enforced table |
| 4.8 | `_tail()` reads a whole log to return its end | Confirmed (`control_plane_api.py`). `run_log()` already read a bounded slice | `_tail()` seeks to at most 4 x `TAIL` bytes from the end (UTF-8 needs at most four bytes a character) and keeps universal newlines, so its output is the same | `TailTests` (`tests/test_control_plane_api.py`): equal to a full read on a 400 KB mixed-script CRLF log, one bounded read |

## Checked and not a code defect

| # | Review item | Finding |
|---|---|---|
| 8 | macOS jobs cancelled in Tests run #184 | Both cancelled macOS jobs (and the macOS 3.10 job cancelled in the run for `fc740b6`) carry the annotation "The job was not acquired by Runner of type hosted even after multiple attempts" and "Due to capacity constraints, jobs targeting macOS arm64 runners may experience longer queue times". GitHub's hosted macOS capacity cancelled them before they ran tests; neither the code nor the 120-minute job timeout did. Re-running the jobs is enough |
| 6 | Three independently edited copies of every skill | Already met. `skills/` is canonical; each `.claude/skills/*/SKILL.md` and `.agents/skills/*/SKILL.md` is a thin wrapper that only points to it (`test_both_host_wrappers_resolve_to_shared_skill`), and `skill_inventory.py` hashes the shared content |
| 4.8 | Console polls every 3 s | Partly met. TanStack Query does not poll a hidden tab by default (`refetchIntervalInBackground` is false), and the slower panels poll at 6 s and 9 s. Pagination or Server-Sent Events wait for a measured need, as the review itself says |
| 9 | Production blockers (runtime isolation, branch protection, signed receipts) and security settings | Already recorded as blockers in [AUDIT.md](AUDIT.md) and [REPOSITORY_SETTINGS.md](REPOSITORY_SETTINGS.md). Turning on the dependency graph, private vulnerability reporting and Dependabot alerts, and applying the `main` ruleset, are owner actions; the `dependency-review` check fails on every PR until the dependency graph is on |
| 10 | Ruff, gradual typing | Ruff runs in CI since PR #26. mypy was deferred there (A9) for the same reason it would be now |

## Valid, planned as separate pull requests

The review asks that file moves never share a PR with behaviour changes, and that
existing entry points keep working. Each step below is one PR that moves code without
changing behaviour, keeps the old module importable as a re-export, and passes the full
cross-platform suite and `scripts/checksums.py --check`.

| Phase | Review item | Step |
|---|---|---|
| 1 | 4.3 | Split `runtime.py` (466 lines) along the lines the review lists: configuration, exceptions, git, paths, locks, process control and scope, with `runtime.py` re-exporting them. First, because most modules import it |
| 2 | 4.1 | Move CLI parsing and command dispatch out of `factory.py` (918 lines) into per-command modules; publication, reconcile and refresh move next to the services they call. `python factory.py ...` stays the entry point |
| 3 | 4.2 | Split `control_plane_api.py` (1,140 lines) into per-feature query modules behind the same read-only, loopback-only server |
| 4 | 4.6 | Versioned SQLite migrations in place of `initialize_db`'s conditional `ALTER TABLE`s, with upgrade tests that open databases written by 0.4.x and 0.5.x |
| 5 | 4.5 | A provider interface for `agent_bridge.py` (Claude Code, Codex, scripted), keeping strict routing receipts and reviewer-environment isolation. Needs a short design first |
| 6 | 5, 7 | Console feature folders and runtime validation of API responses; architecture decision records for SQLite, worktrees, dual review and human-controlled merge |

## Needs the owner's decision

| # | Review item | Why it is not done here |
|---|---|---|
| 2, 3 | Move every module into a `src/code_factory/` package and the docs into subfolders | The 22 Dec audit declined the same move (A25) because it breaks `python factory.py`, the scripts, every doc link and the checksums while fixing no defect. This review argues for it as the basis for future growth. The phased splits above deliver most of the navigability without moving every file; a full package move would come after them, with compatibility wrappers, if the owner wants it |

## Not applicable now

| # | Review item | Why |
|---|---|---|
| 12 | Machine-learning workflow packages | The review itself places it after the core is stable, and models and datasets belong in other repositories |
