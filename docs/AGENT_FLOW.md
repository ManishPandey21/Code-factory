# How the factory divides work

This page maps a common "agent team" model (orchestrator, planner, builders,
tester, reviewer, deployment) onto the code. There is **one coordinator** and a set
of **single-purpose leaf agents** that cannot start agents of their own. Two of the
usual roles, Tester and Deployment, are not agents here.

## Rules of the split

- **The controller owns state.** `factory.py` is deterministic Python. It selects
  tickets, creates worktrees, runs checks, commits and writes the SQLite ledger.
  Agents never change ticket state.
- **Each leaf agent is a fresh process** with no conversation history. It returns a
  commit's worth of edits, a review or an assessment.
- **No nested agents.** Builder and reviewer prompts set a subagent budget of zero
  and forbid committing, pushing and merging.
- **Little runs at once.** At most two tickets per run, and at most two agent or
  check commands at a time.
- **A ticket starts only if** it is not held, every dependency is **MERGED** into the
  base (reviewed is not enough) and its paths overlap no unmerged or in-flight
  candidate. The `run` preview says why each other ticket waits.

## Roles

| Common role | What exists here |
|---|---|
| **Orchestrator** | The **coordinator session** (Claude or Codex) talks to you and decides what comes next. The **runner** (`factory.py`, not an AI) does the state changes. `autopilot` is the runner in a bounded loop. See [coordinator session](COORDINATOR.md). |
| **Coordinator fan-out** | Optional: the coordinator hands research and review questions to up to two **read-only workers** in cold checkouts (`Agent` tool or `fan-out`). They cannot fan out further, and code changes are still tickets. See [COORDINATOR.md](COORDINATOR.md#agent-tool-and-parallel-workers). |
| **Planner / Architect** | Two routes. The coordinator session plans with you (grill, spec and tickets skills, or the [EGM design workflow](EGM_WORKFLOW.md), where you approve the design and `egm.py` binds it to tickets by hash). Or you add a **goal** and the read-only `planner` agent proposes tickets; each waits for your `proposal approve` or `reject`. See [autopilot](AUTOPILOT.md#goals-and-the-planner). |
| **Frontend / Backend Builder** | **One builder per ticket**, chosen by risk and complexity: `builder_routine`, `builder_complex` or `builder_critical` (configurations without them use the command for the ticket's `role`). It works in its own worktree and may edit only the declared paths, never existing tests or lockfiles. See [models and agents](MODELS_AND_AGENTS.md). |
| **Tester** | **The runner, not an agent.** For each review lens it clones the candidate cold and runs the checks. Each must produce a named-test report with at least `min_tests`, and a **negative control** (a planted defect) must make the expected tests fail. See [named evidence](NAMED_EVIDENCE.md). |
| **QA / Reviewer** | Fresh reviewers, one per lens: `standards` and `spec` always, specialists when changed paths match `review_policy`. They never see builder transcripts. An optional independent **risk assessor** then rates the change. See [assurance and operations](ASSURANCE_OPERATIONS.md). |
| **Deployment / DevOps** | **No deployment and no merge.** `publish` opens a **draft PR** for a READY ticket; a person merges, and the runner records MERGED from Git history. |

## Gates

- **Human Gate.** A candidate whose risk needs a person waits in `AWAITING_HUMAN`
  for `factory.py approve`, or the console's [Human Gate](CONTROL_PLANE.md) shows you
  that command. `inbox` lists everything waiting on you.
- **Approval policy.** A committed [`approval_policy`](AUTOPILOT.md#standing-approval-policy-optional)
  lets the controller (`policy-approve`) sign off low or medium risk gates. It never
  signs off high or critical risk, critical tickets, an assessor's request for a
  human, protected paths or repaired candidates.

## Flowchart

```mermaid
flowchart TD
  H([You]) --> C[Coordinator session]
  C -. read-only questions .-> W[Fan-out workers]
  C -->|design and tickets| ADD[factory.py add]
  C -->|goal| PL[Planner agent<br/>proposes tickets]
  PL --> PA{You approve<br/>the proposal?}
  PA -- yes --> L
  PA -- no --> PL
  ADD --> L[(Ledger: PENDING)]
  L --> S[Runner: not held, dependencies MERGED,<br/>no path overlap]
  S --> B[Builder agent in its own worktree]
  B --> CM[Runner: scope checks, one commit]
  CM --> T[Runner: cold-clone checks<br/>and negative controls]
  T --> R[Review lenses]
  R --> RK[Risk assessor, if configured]
  RK --> V{All lenses PASS?}
  T -. check failure .-> BL[BLOCKED]
  V -- no --> BL
  V -- yes --> G{Needs a human<br/>at this risk?}
  G -- no --> RD[READY]
  G -- yes --> AH[AWAITING_HUMAN]
  AH -->|factory.py approve, or approval_policy| RD

  BL --> Q{Recorded review findings,<br/>repair_policy.auto on,<br/>every finding routine,<br/>attempts left?}
  Q -- "yes: after run --execute" --> AR[repair --auto:<br/>fix only those findings,<br/>from the prior candidate]
  Q -- "yes: autopilot, counted step" --> AR
  Q -- no --> HU[You: repair, retry,<br/>reject or supersede]
  AR --> B
  HU -->|repair| B
  HU -->|retry| L

  RD -->|factory.py publish| PR[Draft PR]
  PR --> M([A person reviews and merges])
  M --> MG[MERGED: dependent tickets can start]
```

## Automatic repair

`repair_policy.auto` is the one switch for repairing review findings without a
person. A deterministic classifier accepts only findings whose whole text is a
mechanical lint, import, test-naming or formatting form; the
[full list of conditions](ASSURANCE_OPERATIONS.md#automatic-repair-of-routine-findings)
says what goes to you instead. It runs in two places:

- **`run --execute`** repairs the tickets that run built, until they pass or it must
  stop. `--no-auto-repair` skips this.
- **[`autopilot`](AUTOPILOT.md)** runs `run --no-auto-repair` and schedules each
  `repair --auto` as its own step, checked against its step and time budgets.

Either way the repair uses one of the ticket's at most three attempts, and the new
candidate goes through every check, review and risk gate again. It is never
approved by policy or published automatically.

Apart from that, failures without review findings (such as a failed check) are not
classified: you `retry` them, or autopilot retries each distinct one once. A failed,
allowlisted GitHub Actions run can be the source of a manual
`repair --source github`.

## Ticket states

PENDING → RUNNING → REVIEWING → BLOCKED, AWAITING_HUMAN or READY → MERGED (after a
person merges the pull request). REJECTED ends a candidate. A new candidate
discards the earlier one's evidence.

You still make the decisions that matter: the design or proposals, the risk gates,
findings that need judgement and the merge.
