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

1. Reads `status`.
2. **Publishes** READY candidates without a PR (only with `--publish`; draft only).
3. **Never repairs review findings itself.** With `repair_policy.auto`, the `run`
   step repairs findings that the deterministic classifier finds all routine (lint,
   imports, test naming, formatting); see
   [ASSURANCE_OPERATIONS.md](ASSURANCE_OPERATIONS.md#automatic-repair-of-routine-findings).
   Any other BLOCKED candidate with a CHANGES_REQUIRED review goes to the inbox with
   the classifier's reason and the exact `repair` (or `retry`) command.
4. **Retries** any other BLOCKED ticket once per distinct failure.
5. **Runs** whatever `run` would select (dependencies merged, no path overlap,
   at most `max_parallel`).
6. Repeats until a round changes nothing (`quiescent`), or a budget stops it.

Every step is an ordinary `factory.py` subcommand in a child process, so the
coordinator lock, attempt budget, holds, evidence revalidation and ledger events
apply exactly as if you had typed it. The autopilot holds only `autopilot.lock`.

## What it never does

- Approve a risk gate on its own judgement: only the controller's `policy-approve`,
  under the committed policy you wrote, can sign one off. It never merges, deploys or
  rejects a ticket.
- Release holds, recover in-flight tickets, or touch held tickets at all.
- Edit configuration, checks, review/risk policy, or its own budgets.
- Retry a failure it has already retried: identical failures (after removing
  SHAs, paths and numbers) are escalated, like ARTEX's fail-loop detector.
- Retry errors that say to inspect first (partial publication, recovered stale work).
- Spend beyond the attempt budget shared by `retry`/`repair` (at most three attempts).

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
Builders cannot edit it (`.infra-factory` is protected). A declined candidate shows
in `inbox` with the reason. Preview one decision by hand with
`factory.py policy-approve --ticket ID --head SHA --risk-digest DIGEST`.

Candidates below your `human_review_levels` never needed a person in the first
place; the policy only applies to gates that do.

## Budgets

| Option | Default | Meaning |
|---|---|---|
| `--max-steps` | 6 | `run`/`repair` invocations (the steps that start agents) |
| `--max-minutes` | 240 | wall clock; a step starts only if one full `timeout_seconds` still fits |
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

1. Coordinator session writes tickets and `add`s them.
2. `autopilot --execute --publish` builds, verifies, repairs routine findings and
   opens draft PRs for every independent ticket.
3. You read the inbox: merge the drafts you accept, answer risk gates with
   `approve`, diagnose escalations.
4. `autopilot --execute --publish` again: dependents of what you merged now run.

Merging stays human on purpose: [AUDIT.md](AUDIT.md#production-release-blockers-and-required-acceptance)
blockers 1–3 (isolated identities, trusted signed verification, server-side merge
boundary) are not solved by a local loop.
