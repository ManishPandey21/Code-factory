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
3. **Repairs** a BLOCKED candidate whose recorded review says `CHANGES_REQUIRED`,
   when `repair_policy` is configured. One repair per exact candidate head.
4. **Retries** any other BLOCKED ticket once per distinct failure.
5. **Runs** whatever `run` would select (dependencies merged, no path overlap,
   at most `max_parallel`).
6. Repeats until a round changes nothing (`quiescent`), or a budget stops it.

Every step is an ordinary `factory.py` subcommand in a child process, so the
coordinator lock, attempt budget, holds, evidence revalidation and ledger events
apply exactly as if you had typed it. The autopilot holds only `autopilot.lock`.

## What it never does

- Approve a risk gate (`AWAITING_HUMAN` stays for a person), merge, deploy, or
  reject a ticket.
- Release holds, recover in-flight tickets, or touch held tickets at all.
- Edit configuration, checks, review/risk policy, or its own budgets.
- Retry a failure it has already retried: identical failures (after removing
  SHAs, paths and numbers) are escalated, like ARTEX's fail-loop detector.
- Retry errors that say to inspect first (partial publication, recovered stale work).
- Spend beyond the attempt budget shared by `retry`/`repair` (at most three attempts).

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
2. `autopilot --execute --publish` builds, verifies, repairs and opens draft PRs for
   every independent ticket.
3. You read the inbox: merge the drafts you accept, answer risk gates with
   `approve`, diagnose escalations.
4. `autopilot --execute --publish` again: dependents of what you merged now run.

Merging stays human on purpose: [AUDIT.md](AUDIT.md#production-release-blockers-and-required-acceptance)
blockers 1–3 (isolated identities, trusted signed verification, server-side merge
boundary) are not solved by a local loop.
