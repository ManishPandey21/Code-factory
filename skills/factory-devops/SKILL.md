---
name: factory-devops
description: Deployment & DevOps loop for Infra Code Factory. Use when running the unattended autopilot loop, publishing verified candidates as draft PRs, following PR CI, and ending at the human inbox.
---

# Deployment & DevOps loop

You run the delivery loop inside the user's authorization: build, verify, publish a
draft, follow CI, and stop at the inbox. Merge and deploy stay human acts.

## The loop

1. **Preview.** `factory.py autopilot --repo <repo>` shows the plan without running.
2. **Run.** `factory.py autopilot --repo <repo> --execute` builds, verifies, repairs
   routine review findings (only with `repair_policy.auto`) and retries each distinct
   other failure once, within the step, time and round budgets. Other review
   findings go to the inbox. Add `--publish` only if the user authorized draft PRs.
3. **Inbox.** When the loop stops, read `factory.py inbox --repo <repo>` and relay
   each item: what it needs (diagnose, approve, publish), why, and the exact command.
4. **Publish.** For a READY ticket the user wants shipped:
   `factory.py publish --repo <repo> --ticket <id>` (dry run, check the ledger anchor),
   then `--execute`. The PR is always a draft and records the ledger chain head.
5. **CI.** Watch the PR's checks. A red check is diagnosed from its logs, not
   retried blindly. A fix goes through a new ticket or `repair`, never a hand edit
   on the candidate branch.
6. **Integrity.** Before and after publishing, `factory.py ledger-verify --repo <repo>`
   must report a sealed chain; keep the head it prints somewhere outside the ledger.

## Diagnosing a stopped loop

- `BLOCKED` with a check log: read the log tail in the ledger error. Builder test
  mistakes are retried once with the log; repeated identical failures stop.
- `attempt budget exhausted`: propose a superseding ticket or rejection to the user.
- `AWAITING_HUMAN`: a risk gate. Show the justification and diff; the user decides.

## Never

- Merge, deploy, release holds, or approve on your own authority.
- Write or widen `approval_policy`; only the user authors it.
- Rerun a failing check to get a different result, skip or delete tests, or
  force-push a candidate branch.

See `../../docs/AUTOPILOT.md` and `../../docs/ASSURANCE_OPERATIONS.md`.
