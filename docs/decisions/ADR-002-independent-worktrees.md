# ADR 002: Builders in worktrees, checks and reviews in independent clones

**Status:** Accepted · **Recorded:** 2026-12-25

## Context

Several builders can work at once, and each must not see or disturb another's changes or the
operator's checkout. The evidence a reviewer sees must come from the committed candidate
alone, not from files a builder left behind, ignored files, or the builder's Git settings and
hooks.

## Decision

- Each builder run gets its own Git worktree and branch from the exact base commit, under the
  factory's home (`dispatch.py`). The candidate is exactly one commit above the base, and its
  changed paths must stay within the ticket's declared paths.
- Commits are made with an empty hooks directory and `--no-verify`, so repository hooks cannot
  restage or amend the candidate.
- Cold checks and each review lens run in a new repository built by `cold_workspace.py`
  (`clone_candidate`). It fetches only the head and base objects. It has no hardlinks,
  alternates, copied configuration, hooks or remote, and never reuses an existing folder.
  Check processes get a scrubbed environment.
- Tickets whose paths overlap are not dispatched together while an earlier candidate still
  holds those paths.

## Consequences

- Parallel builders cannot collide in the file system, and reviewers judge what was committed.
- This is a reproducibility control, not an operating-system sandbox. A process running as the
  same user can still reach other files, processes and the network.
- Disk use grows with attempts. Old worktrees are listed in the console's Ledger view and can
  be pruned.

## Alternatives considered

- **One shared checkout with branches:** builders would block each other and see each other's files.
- **Reviewing in the builder's worktree:** leftover or ignored files could change what checks see.
- **Containers per run:** stronger isolation, but a runtime dependency the factory does not require.
