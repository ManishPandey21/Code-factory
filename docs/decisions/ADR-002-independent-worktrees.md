# ADR 002: Builders in worktrees, checks and reviews in independent clones

**Status:** Accepted · **Recorded:** 2026-12-25

## Context

Several builders can work at once, and each must not see or disturb another's changes or the
operator's checkout. The evidence a reviewer sees must come from the committed candidate
alone, not from files a builder left behind, ignored files, or the builder's Git settings and
hooks.

## Decision

- Each builder run gets its own Git worktree and branch from the exact base commit, under the
  worktree root (`workspace/paths.py`): `<home>/worktrees`, beside the repository when the home
  is inside `.git`, or `INFRA_FACTORY_WORKTREES`. The candidate is exactly one commit above the base, and its
  changed paths must stay within the ticket's declared paths.
- Commits are made with an empty hooks directory and `--no-verify`, so repository hooks cannot
  restage or amend the candidate.
- Cold checks and each review lens run in a new repository built by `cold_workspace.py`
  (`clone_candidate`). It fetches only the head and base commits and their history, with no
  other refs. It has no hardlinks,
  alternates, copied configuration, hooks or remote, and never reuses an existing folder.
  Check processes get a scrubbed environment.
- Tickets whose paths overlap are not dispatched together while an earlier candidate still
  holds those paths.

## Consequences

- Parallel builders do not share a checkout, and reviewers judge what was committed.
- This is a reproducibility control, not an operating-system sandbox. A process running as the
  same user can still reach other files, processes and the network.
- Disk use grows with attempts. The console's Ledger view lists old worktrees and marks those
  Git considers prunable; removing them is a manual `git worktree remove` or `prune`.

## Alternatives considered

- **One shared checkout with branches:** builders would block each other and see each other's files.
- **Reviewing in the builder's worktree:** leftover or ignored files could change what checks see.
- **Containers per run:** stronger isolation, but a runtime dependency the factory does not require.
