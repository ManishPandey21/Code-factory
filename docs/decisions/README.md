# Architecture decision records

Each record explains one design decision: the problem, what was decided, and what follows from
it. Read them before changing the part of the factory they cover, and add one when you make a
decision that a later contributor, human or agent, would otherwise have to rediscover.

| Record | Decision |
|---|---|
| [ADR 001](ADR-001-use-sqlite.md) | One local SQLite ledger with a hash chain, versioned by numbered migrations |
| [ADR 002](ADR-002-independent-worktrees.md) | Builders work in their own Git worktree; checks and reviews run in fresh, independent clones |
| [ADR 003](ADR-003-dual-independent-review.md) | Every candidate gets at least two independent review lenses, plus an optional risk assessor |
| [ADR 004](ADR-004-human-controlled-merge.md) | The factory never merges; a person does, and approvals are bound to the exact candidate |
| [ADR 005](ADR-005-ai-provider-abstraction.md) | Agent CLIs run behind one provider interface; the safety checks stay in the bridge core |
| [ADR 006](ADR-006-modular-monorepo.md) | One repository, standard-library Python split into packages in place, with re-exports |
| [ADR 007](ADR-007-console-feature-folders.md) | The console groups each view's code in a feature folder |
| [ADR 008](ADR-008-check-api-responses.md) | The console checks every API response at runtime, against checks tested on real responses |
| [ADR 009](ADR-009-src-package.md) | The factory's modules live in `src/code_factory/`, with forwarders at the old names |

## Format

Copy an existing record. Number records in order and never reuse a number. A record has a
**Status** (Proposed, Accepted, or Superseded by ADR N), the date it was recorded, and four
parts: Context, Decision, Consequences and, where useful, Alternatives considered. To change
a decision, add a new record that supersedes the old one, and change only the old record's
status line.

ADRs 001 to 006 record decisions that the code already embodied when the records were written
(25 December 2026), following the architecture review of 23 December 2026
([summary](../ARCHITECTURE_REVIEW_2026_12_23.md)).
