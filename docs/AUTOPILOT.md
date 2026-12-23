# Autopilot: a supervised closed loop

`autopilot` drives tickets from PENDING to a verified candidate (and, with
`--publish`, to a draft PR) without a person typing each next command. It stops
when the only remaining work needs a person, and prints one **inbox** that says
exactly what that is. The design follows the planner/worker loop of ARTEX
([review](ARTEX_REVIEW.md)): read the ledger, dispatch the next guarded step, wake
on the change, repeat.

```bash
python factory.py autopilot --repo /path/to/project             # preview the first round
python factory.py autopilot --repo /path/to/project --execute   # act
python factory.py autopilot --repo /path/to/project --execute --publish
python factory.py inbox --repo /path/to/project                 # what needs a person now
```

## What it does each round

1. **Reconciles** merges (only with `--execute`): `factory.py reconcile --execute`
   records every candidate whose exact head is now in the base as MERGED, and puts
   back any MERGED ticket whose head left the base (see
   [recovery](RECOVERY.md#merges-recognized-by-ancestry)). It runs first, so a merge
   you made with nothing else waiting is still recorded, and a merged candidate is
   never published. A refusal (dirty base, uncommitted configuration) stops the round.
   The preview writes nothing.
2. Reads `status`, including whether each candidate's evidence is still current
   (`verification_current`, and `verification_error` with the reason when it is not).
3. **Refreshes** a stale candidate whose base moved: a READY or AWAITING_HUMAN ticket
   without a draft PR whose evidence no longer verifies because, for example, a sibling
   was merged. `factory.py refresh --ticket ID` moves it back to PENDING and this
   round's `run` rebuilds it on the current base, spending no attempt. Autopilot
   refreshes only when the candidate's build base differs from the current base: any
   other stale cause (a touched worktree, edited evidence) goes to the inbox as
   "diagnose", because a rebuild would spend an attempt and might discard good work;
   fix the cause, then `refresh` it yourself or `reject` it. One refresh per ticket and
   base: a refused refresh, or a candidate already refreshed once on this base, goes to
   the inbox instead of looping. A candidate refused only because the configuration is
   not committed or differs from the committed one, or because the base checkout is
   dirty or not at `base_ref`, is not stale: the inbox says "fix the base checkout or
   commit/revert the configuration". One whose head is already in the base is recorded
   by reconcile.
4. **Publishes** READY candidates without a PR whose evidence is current (only with
   `--publish`; draft only). A stale candidate is never published or signed off by
   `policy-approve`; it is refreshed instead.
5. **Repairs** a BLOCKED candidate whose recorded review says `CHANGES_REQUIRED`
   only when `repair_policy.auto` is set and every finding is
   [routine](ASSURANCE_OPERATIONS.md#automatic-repair-of-routine-findings): it runs
   `repair --auto` as a counted step, once per exact candidate head. Every other
   review finding goes to the inbox (see [Review findings](#review-findings)).
6. **Retries** any other BLOCKED ticket once per distinct failure.
7. **Runs** whatever `run` would select (dependencies merged, no path overlap,
   at most `max_parallel`), with `--no-auto-repair`, so a run and a repair are never
   one step.
8. **Plans**: runs the planner once for each OPEN goal whose records changed since
   its last run (see [Goals and the planner](#goals-and-the-planner)).
9. Repeats until a round changes nothing (`quiescent`), or a budget stops it.

Every step is an ordinary `factory.py` subcommand in a child process, so the
coordinator lock, attempt budget, holds, evidence revalidation and ledger events
apply exactly as if you had typed it. The autopilot holds only `autopilot.lock`.

## Review findings

Autopilot never repairs a finding the classifier refuses. The inbox item reads
`review findings need a person (REASON); read them, then: COMMAND`, and its
`command` is that command:

| Configuration | Command |
|---|---|
| `repair_policy` set | `factory.py repair --ticket T --head H --source review --execute` |
| no `repair_policy` | `factory.py retry --ticket T` |

So without `repair_policy`, autopilot no longer retries a review-blocked ticket.
When routine findings remain after an automatic repair of the same findings, it
schedules no further repair and the item reads `routine findings remained after an
automatic repair; read them, then: COMMAND`. Findings it has already seen for the
ticket are reported as a repair loop.

**Upgrading:** autopilot used to repair any finding when `repair_policy` was set. To
keep unattended repair of lint, import, test-naming or formatting findings, add
`"auto": {"categories": [...]}` to `repair_policy` and commit the configuration.

## What it never does

- Approve a risk gate on its own judgement: only the controller's `policy-approve`,
  under the committed policy you wrote, can sign one off. It never merges, deploys or
  rejects a ticket.
- Release holds, recover in-flight tickets, or touch held tickets at all.
- Edit configuration, checks, review/risk policy, or its own budgets.
- Retry a failure it has already retried: identical failures (after removing
  SHAs, paths and numbers) are escalated, like ARTEX's fail-loop detector.
- Repair a review finding the classifier refuses, or retry a ticket blocked by
  review findings.
- Retry errors that say to inspect first (partial publication, recovered stale work,
  lost merge ancestry).
- Spend beyond the attempt budget shared by `retry`/`repair` (at most three attempts).
- Approve or reject a planner proposal, or close, reopen, replan or abandon a goal. Only
  `factory.py proposal approve|reject` and `factory.py goal close|reopen|replan|abandon`,
  with `--reviewer` and `--note`, do that; `policy-approve` cannot.

## Goals and the planner

A goal is a broad objective the planner turns into tickets. You add it once:

```bash
python factory.py goal add --repo /path/to/project --file goal.json
```

```json
{"id": "PRICE", "objective": "Checkout pricing with discounts and receipts",
 "acceptance": ["..."], "paths": ["pricing", "tests"], "max_tickets": 8, "max_planner_runs": 8}
```

`max_tickets` is one limit for every way a ticket joins a goal. It counts every ticket
of the goal, whatever its state (MERGED and REJECTED included), plus the goal's PROPOSED
proposals. The planner, `add --ticket`, `intake` and `proposal approve` all check it in
the transaction that inserts the ticket (the coordinator lock is held), and a refusal
exits 2. Approving a proposal consumes its own slot, so it is refused only when other
tickets and proposals already fill the goal; replaying an approved ticket with
`add --idempotent` is never refused. To go past the limit on purpose, run
`add --ticket T --over-limit --reviewer NAME --note TEXT`; both are required and are
recorded in the ticket's PENDING event (`override`). `--over-limit` applies only to a
ticket with a `goal`. `proposal approve` and `intake` have no override: their refusal
says to reject another pending proposal (approve only) or to add the ticket by hand
with `add --over-limit`. No command raises `max_tickets` of an existing goal.

Each round, autopilot computes a digest of the goal's records (ticket ids and
states, assets, exploration rows, proposal ids and states). It runs the planner
(`commands.planner`, a read-only clone of base, Read/Grep only, no shell) only when
that digest changed since the last run, the goal has no pending proposals, no
approved work that can still run (a PENDING goal ticket that is not held and does
not wait on a BLOCKED or REJECTED ticket), and `planner_runs < max_planner_runs`.
Each run counts against `--max-steps` and the goal's budget, whether it succeeds or
fails. `factory.py plan --goal G --execute` runs it by hand under the same checks.

Each run's `planner_run` event on `goal:<id>` pins what the planner ran with, as a
builder is pinned: `prompt_sha256` (the exact prompt bytes, kept as
`planner-prompt.txt` in the run's logs), `skill_files` (sha256 of each file of the
planner skill), `toolchain_sha256` (a hash of the external commands and skills the
factory pins) and `config_sha256`. If a pinned command, skill or the configuration
changes while the planner runs, the run fails and none of its proposals are stored.

The read-only clone (`planner-<home tag>-<goal>-<stamp>` under the worktree root,
where the tag is eight hex digits naming this factory home) is removed when the run
ends, whether it succeeded or failed; its logs stay. A run also removes clones this
home's earlier runs left behind, and, when no `INFRA_FACTORY_WORKTREES` is set (so
no other repository shares the root), untagged `planner-<goal>-<stamp>` clones of
earlier versions. Cleanup never fails a run: what could not be removed is recorded
as a `planner_cleanup_failed` goal event.

The planner's records also list **overlapping** tickets: open tickets outside the
goal (no goal, or another goal) whose paths touch the goal's paths. A goal ticket
on those paths cannot start until that ticket is merged or rejected, so the planner
is told to choose other paths or to name the ticket in `depends_on`, which the
proposal checks then accept. Changes to these tickets do not wake the planner.

Expect about two runs per ticket at most: one that proposes it and one after the
approved work it belongs to has settled (merged, blocked or rejected, or verified
with nothing else approved waiting). A chain of three tickets approved at once
costs about four runs. The default `max_planner_runs` is 8; raise it per goal in
goal.json, or later with `goal replan --extra-runs N`.

A proposal whose id is taken by a ticket or an earlier proposal (or is not a valid
id, or repeats a sibling's) gets `<GOAL>-P<n>`; the ids the planner chose that are
kept are reserved first, so the result depends only on the answer and the ledger.
Sibling `depends_on` and `supersedes` that named a taken id are rewritten to the new
one. Each renamed proposal records `renamed_from`, and the run records one
`proposal_ids` event on `goal:<id>` with the whole `mapping` used for the rewrite and
every `renamed` entry.

The planner only proposes. Each proposal waits in `inbox` and in the console's
Human Gate as **approve plan**, until you decide:

```bash
python factory.py proposal approve --repo /path/to/project --id P --reviewer "NAME" --note "..."
python factory.py proposal reject  --repo /path/to/project --id P --reviewer "NAME" --note "..."
```

An approved proposal becomes a normal PENDING ticket, linked to its goal; autopilot
builds it on the next round. Approval checks every `depends_on` again as the ledger
is then: it is refused, and nothing is written, when a dependency is a ticket that
has since been rejected or superseded, no longer exists, or lies outside the goal and
is neither MERGED nor an open ticket overlapping the goal paths, or when it is a
proposal that is not APPROVED. Open tickets of the same goal stay valid
dependencies. A rejection note is shown to the planner on its next run, and
proposals that depend on a rejected one become INVALID. When the planner says every
acceptance criterion is met, the goal moves to COMPLETE_PROPOSED and the inbox asks
you to **confirm goal complete**:

```bash
python factory.py goal close  --repo /path/to/project --goal G --reviewer "NAME" --note "..."
python factory.py goal reopen --repo /path/to/project --goal G --reviewer "NAME" --note "..."
```

Closing or abandoning a goal (`goal abandon`, from OPEN or COMPLETE_PROPOSED) marks
its pending proposals INVALID with the reason "goal closed" or "goal abandoned", so
they no longer ask for a decision. Its tickets stay as they are.

A planner run that fails (timeout, crash, output that is not JSON or exceeds 64 KB,
an unreadable planner skill) shows in the inbox as **planner failed** and is not
retried until the goal changes. A goal can also stall after a run that worked: every
proposal was INVALID, nothing was proposed, a `complete` claim was ignored (no
rationale, or valid proposals came with it), or the planner budget is spent. When
nothing approved or in flight will change such a goal, the inbox lists it as
**planner idle** with the last run's outcome. Either way, wake the planner with a
note it will read, granting more runs when the budget is spent:

```bash
python factory.py goal replan --repo /path/to/project --goal G --reviewer "NAME" --note "..."
python factory.py goal replan --repo /path/to/project --goal G --extra-runs 2 --reviewer "NAME" --note "..."
```

`replan` works on an OPEN goal only. It never resets `planner_runs`; `--extra-runs`
raises the goal's `max_planner_runs` (at most 50).

`commands.planner` is optional. Without it (or with a planner skill that cannot be
read), autopilot skips the planner step, keeps building the goal's tickets, and
lists each OPEN goal in the inbox as **planner unavailable**.

When a ticket runs, its builder also gets, fenced as data: the handoff, changed files
and new tests of each ticket it depends on, and the approaches already tried in its
goal that failed. Builders write their handoff to `.factory-handoff.json`; the
controller records it and removes it before the commit.

## Standing approval policy (optional)

By default every `AWAITING_HUMAN` risk gate waits for `approve`. To let routine gates
pass without you, add a policy to `.infra-factory/config.json` (see
[the example](../examples/approval-policy.json)) and commit it through your normal
review. With it, autopilot asks the controller to run `policy-approve` on each
waiting candidate; the controller (not a model) applies these rules:

| Rule | Effect |
|---|---|
| `max_level` is `low` or `medium` | `high` and `critical` can never be configured, so they always need you |
| assessor set `requires_human` | always waits for you, whatever the level |
| ticket role `critical` | always waits for you |
| produced by a repair | always waits for you |
| protected paths or `exclude_paths` touched | always waits for you |

An approval is recorded on the exact candidate as `decided_by: policy`, naming the
policy `author` and `note`, and is bound to the configuration hash. Editing the
policy invalidates every earlier candidate, so it cannot be widened retroactively.
Builders cannot edit it (`.infra-factory` is protected).

Only the committed policy counts. Every `--execute` operation (`run`, `approve`,
`publish`, `repair`, `policy-approve`, `reconcile`, `autopilot`, and `refresh`, which has no preview) refuses unless
`.infra-factory/config.json` is committed at the base and equal to the active
configuration (compared as parsed JSON, so line endings and key order do not matter).
An untracked config, as `init` leaves it, or a local edit never approves anything, and
autopilot does not attempt `policy-approve` while the committed configuration differs.
Before you commit, `init`, `status`, `inbox` and the `run` and `reconcile` previews work. Previews of an
existing candidate (`publish`, `repair` and `policy-approve` without `--execute`) are
refused too until the configuration is committed, because they verify the candidate. `plan`, `intake`
and `link-issue` only create or link tickets and are not gated. A declined candidate
shows in `inbox` with the reason. Once the configuration is committed, preview one
decision by hand with `factory.py policy-approve --ticket ID --head SHA --risk-digest DIGEST`.

Candidates below your `human_review_levels` never needed a person in the first
place; the policy only applies to gates that do.

## Context breaker

A builder's prompt is kept under a token budget, and a compactor model summarises old
history. If that compactor fails `breaker_failures` times in a row, the inbox shows
**context breaker open** with the command
`factory.py context reset-breaker --ticket ID --reviewer "NAME"`. Builders keep running
meanwhile; only the summarising step is paused. Inspect boundaries with
`factory.py context show`. See [context-window management](CONTEXT_WINDOW.md).

## Budgets

| Option | Default | Meaning |
|---|---|---|
| `--max-steps` | 6 | `run`/`repair`/`plan` invocations (the steps that start agents) |
| `--max-minutes` | 240 | wall clock, a hard limit: an agent step starts only if one full `timeout_seconds` still fits, and no step outlives the deadline. A step still running at the deadline gets SIGTERM (CTRL_BREAK on Windows), so the controller kills its agents, records the ticket BLOCKED and releases the lock; after 30 s its process group is killed. On Windows the stop signal reaches the controller only between Python steps, so a controller blocked waiting may be killed without unwinding: its ticket then stays RUNNING with a dead owner, and `factory.py recover --ticket ID` (see [RECOVERY.md](RECOVERY.md)) moves it to BLOCKED and removes the dead owner's lock. The journal gets a `timeout` event and the run stops with `time budget expired during <step>` |
| `--max-rounds` | 12 | planning rounds |

Exit code 0 means quiescent or preview; 3 means a budget stopped it (rerun later
to continue); 2 means the controller refused (for example a dirty base checkout).

## State

Under the Git common directory's `infra-factory/autopilot/`:

- `journal.jsonl`: every plan, step (with exit code and error tail) and stop summary.
- `memory.json`: failure fingerprints per ticket, attempted repairs/publications and
  the last escalations. It persists so a second autopilot never re-enters a known
  loop. After you fix the cause of an escalation, use the normal `retry` command;
  delete a ticket's entry from `memory.json` only if you want autopilot to try it
  again itself.

## Typical minimum-intervention day

1. Coordinator session writes tickets and `add`s them, or you add a goal and approve
   the planner's proposals.
2. `autopilot --execute --publish` builds, verifies, repairs routine findings (with
   `repair_policy.auto`) and opens draft PRs for every independent ticket that was
   not repaired; you publish repaired candidates yourself.
3. You read the inbox: merge the drafts you accept, answer risk gates with
   `approve`, approve or reject proposals, diagnose escalations.
4. `autopilot --execute --publish` again: dependents of what you merged now run.

Merging stays human on purpose: [AUDIT.md](AUDIT.md#production-release-blockers-and-required-acceptance)
blockers 1–3 (isolated identities, trusted signed verification, server-side merge
boundary) are not solved by a local loop.
