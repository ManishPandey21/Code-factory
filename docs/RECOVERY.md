# Recovery commands and limits

What to run when a ticket or the controller is stuck. Every command takes
`--repo PATH`; ticket commands also take `--ticket ID`. Nothing here deletes
retained work, resets your base branch or kills processes the factory did not start.

## Commands

| Situation | Command | What it does |
|---|---|---|
| A ticket is BLOCKED and you have diagnosed why | `retry --repo PATH --ticket ID` | Requeues it. Old evidence is kept; the next run uses a fresh worktree. At most three attempts in total. Does not restart a running task. |
| You do not want a candidate | `reject --repo PATH --ticket ID --expect-head SHA\|none --reason TEXT` | Marks an inactive, unmerged candidate REJECTED and records the reason. `--expect-head` is the head you reviewed (`none` for a ticket without one); if the candidate changed since, for example after a repair, the reject is refused and you review the current candidate again. Files and evidence stay; a published draft, its branch and your base are untouched. Close the draft through normal GitHub review. |
| A ticket shows RUNNING or REVIEWING but its process is gone | `recover --repo PATH --ticket ID` | Recovers it only after confirming the local owner process is gone. It does not prove orphaned child processes exited: check them before reusing test resources. |
| `coordinator.lock` was left by a killed controller | `unlock --repo PATH` | Removes the lock only if no ticket is in flight and the recorded owner is a dead process on this machine. |
| Pause or resume an inactive ticket | `hold` / `release` | Durable, versioned holds. See [ticket controls](TICKET_CONTROLS.md). |
| Resubmit after a lost `add` response | `add --idempotent` | Replays identical content; refuses a different ticket under the same ID. |
| You merged a candidate yourself, or rewound the base | `reconcile --repo PATH [--execute]` | Without `--execute`, lists the changes ancestry implies and writes nothing. With it, records them under the coordinator lock (clean base at `base_ref`, committed configuration). See [merges recognized by ancestry](#merges-recognized-by-ancestry). |
| A READY or AWAITING_HUMAN candidate is stale (`status` shows `verification_current: false`; `inbox` says "rebuild against current base", or "diagnose" when autopilot would not refresh it) | `refresh --repo PATH --ticket ID` | Moves the unmerged candidate back to PENDING so the next `run` rebuilds it on the current base. When the base moved since the candidate was built, the rebuild spends no attempt, even at the attempt limit. When it did not (a touched worktree, edited evidence), fix the cause first if you can (remove the stray file and the candidate verifies again); a refresh then spends an attempt like a retry, and at the attempt limit refresh refuses ("Maximum attempt budget reached; a replacement inherits this history"): reject it and add a superseding ticket. The output says which (`free`, `note`). The ledger event is `{"action": "refresh", "reason": VERIFICATION_ERROR, "from": STATE, "head": OLD_HEAD, "base": CURRENT_BASE, "free": BOOL}`; the old worktree, branch and evidence stay on disk. Refused (exit 2) while the ticket has a draft PR (merge it and `reconcile --execute` records the merge, or close it, reject the ticket and add a superseding one; closing alone does not unblock refresh), while the evidence is still current, for a merged, PENDING, in-flight, BLOCKED or REJECTED ticket, for a held ticket, and like `run --execute` unless the base is clean and the configuration committed. Autopilot runs it for you with `--execute` only when the base moved. |
| `inbox` says "fix the base checkout or commit/revert the configuration" | `git status` in the base checkout; commit or revert `.infra-factory/config.json` | The candidate is not stale: the configuration is not committed (or differs from the committed one), or the base checkout has stray changes or is not at `base_ref`. Fix the checkout and the candidate verifies again; refreshing would be refused by the same check. |
| Publishing failed on network or auth | `publish --execute` again | Transport failures leave the ticket READY with an `error` note. A candidate, evidence or remote-base mismatch revokes READY instead. |

Ctrl-C or SIGTERM stops the agents and checks the controller started, releases the
lock and marks in-flight tickets BLOCKED. That counts as an attempt.

## Merges recognized by ancestry

The factory never merges; it notices your merges. `reconcile --execute`, and every
`run --execute` and executed autopilot round, records a READY, AWAITING_HUMAN or
BLOCKED ticket as MERGED once its exact candidate head is an ancestor of the base.
The event keeps the state it left: `{"action": "ancestry", "base": SHA, "previous": STATE}`.

If the base is later rewound or force-pushed so that the head is no longer in it,
the ticket goes back to that recorded state. A BLOCKED review stays BLOCKED and an
unapproved risk gate stays AWAITING_HUMAN; review, checks and head are untouched,
so nothing becomes READY that was not READY. A ledger written before `previous` was
recorded cannot say what the state was, so the ticket becomes BLOCKED with
`Merge ancestry lost; reconcile before retry`. Autopilot does not retry that error:
check what happened to the base, then `retry` or `reject` the ticket yourself.

## Where state lives

- The SQLite ledger, prompts and logs live under the Git common directory's
  `infra-factory/`. This is local state, not a backup: include it in your normal
  local backups and do not publish prompts or logs blindly.
- Builder and reviewer worktrees live beside the repository in
  `<repo>.factory-worktrees/` (agent CLIs refuse to edit files under `.git`).
  Set `INFRA_FACTORY_WORKTREES` to put them elsewhere.
- Worktrees are kept for inspection and recovery. The toolkit never removes them;
  clean them up with normal `git worktree` commands after delivery.
- Each CLI invocation records start/finish metadata in a separate `usage.sqlite3`.
  No prompts or credentials are stored and nothing is uploaded. See
  [usage tracing](USAGE_TRACING.md).

## Limits

- `status` shows recorded state. READY is a historical local result, not a
  production-readiness certificate; `publish` performs the current checks.
- The coordinator lock stops two local runners allocating at once. An editor,
  another OS account or another machine is outside its scope.
- Squash and rebase merges change commit identity, so a dependency merged that way
  does not count as merged. Prefer merges that keep candidate ancestry, or create a
  new reviewed ticket against the new base. Never edit the ledger to fake success.
- Whole-project CI, branch protection and deployment remain your project's job.
  Local worktrees are not a security boundary. See
  [AUDIT.md](AUDIT.md#production-release-blockers-and-required-acceptance).
