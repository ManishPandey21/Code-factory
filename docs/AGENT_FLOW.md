# How the factory divides work between agents

This page explains how the factory divides work, mapped against a common
"agent team" model (orchestrator, planner, builders, tester, reviewer,
deployment). It describes the code as it stands: `dispatch.py`, `factory.py`,
`instructions.py`, `verification_policy.py`, `evidence.py` and `records.py`.

The factory has **one coordinator** and a set of **single-purpose leaf agents**
that cannot start agents of their own. Two of the usual roles, Tester and
Deployment, are not agents here.

## How work is split between agents

- **One coordinator, no nested agents.** Builder and reviewer prompts state
  `Subagent budget is zero` and forbid starting agents, committing, pushing or
  merging (`instructions.py`).
- **Each agent is a separate fresh process.** It is a `claude` or `codex`
  command started through `agent_bridge.py`, which pins provider, model and
  effort and writes a `<result>.routing.json` record. Agents share no
  conversation history.
- **At most two agents run at once.** Two tickets can be built in parallel, and
  their review lenses run two at a time (`max_workers=2`).
- **A ticket is only started if** it is not held, every dependency is **MERGED**
  into the base (reviewed is not enough), and its paths do not overlap any
  unmerged or in-flight ticket (`select_tickets`). The preview explains every
  ticket left waiting.
- **The ledger keeps the record.** A SQLite file holds ticket states and an
  event log. Only the controller writes to it; agents never do.

## How each role maps to the code

| Common role | What exists in the factory |
|---|---|
| **Orchestrator** | The **coordinator** has two parts. The human-facing Claude or Codex session decides product intent and ticket scope. The **runner** (`factory.py`, deterministic Python, not an AI) selects tickets, creates worktrees, runs checks, commits and updates the ledger. |
| **Planner / Architect** | **Not a separate agent.** The coordinator plans with skills: `grill-me` → `to-spec` → `to-tickets` (classic workflow), or the Elephant–Goldfish design workflow. In EGM, fresh Goldfish reviewers critique the design, a human approves it, and `egm.py` binds the approved design to each ticket by hash. Each ticket must describe its `ui`, `api`, `data` and `cross_cutting` impact (or justify non-applicability), plus acceptance criteria and owned paths. See [EGM_WORKFLOW.md](EGM_WORKFLOW.md). |
| **Frontend / Backend Builder** | **One builder per ticket, routed by risk and complexity, not by layer** (`builder_key`): `builder_routine`, `builder_complex` or `builder_critical`. The ticket `role` (frontend, backend or critical) only selects the critical tier. Frontend/backend paths decide **which tests are required**, not which agent builds. The builder works in a fresh worktree with the configured TDD skill and may edit only declared paths, never existing tests, lockfiles or tool configuration. The runner commits and checks the candidate is exactly one in-scope commit above base. See [MODELS_AND_AGENTS.md](MODELS_AND_AGENTS.md). |
| **Tester** | **Not an AI agent; the runner does it** (`cold_checks`). For each review lens the candidate is cloned into an independent cold checkout and the configured checks run there. Each check must produce a named-test report, meet `min_tests`, and pass a **negative control**: a planted defect must make the named tests fail. Minimum kinds: frontend unit, component, visual, e2e; backend unit, api, integration; shared contract. See [NAMED_EVIDENCE.md](NAMED_EVIDENCE.md). |
| **QA / Reviewer** | **Fresh reviewer agents, each with its own cold checkout and test evidence.** `standards` and `spec` always run; specialists (for example security, data, frontend) are added when changed paths match `review_policy`. Reviewers never see builder transcripts. Each returns PASS, CHANGES_REQUIRED or INCONCLUSIVE and must map every acceptance criterion to observed test IDs. An optional independent **risk assessor** then rates the change; high risk sends the ticket to `AWAITING_HUMAN` until `factory.py approve`. See [ASSURANCE_OPERATIONS.md](ASSURANCE_OPERATIONS.md). |
| **Deployment / DevOps loop** | **No deployment and no automatic merge.** `publish` opens a **draft PR** with `gh`, for READY tickets only. A human merges; the runner then marks the ticket MERGED by Git ancestry. The loop is `repair`, run by hand from a recorded failed review or an allowlisted failed GitHub Actions run: one fresh attempt per invocation, at most three attempts in total. With the opt-in `repair_policy.auto`, `run` also repairs reviews whose findings are all routine (lint, imports, test naming, formatting), within the same budget. See [ASSURANCE_OPERATIONS.md](ASSURANCE_OPERATIONS.md#automatic-repair-of-routine-findings). |

## Flowchart

```mermaid
flowchart TD
    H([Owner / Human]) --> C

    subgraph PLAN["Planning: coordinator session"]
        C[Coordinator session<br/>Claude or Codex desktop]
        C --> W{Workflow?}
        W -- classic --> G[grill-me → to-spec → to-tickets]
        W -- EGM --> E[EGM: brainstorm → draft<br/>→ 5 fresh Goldfish reviews → resolve]
        E --> HA[Human approves design<br/>egm.py hash-binds it to tickets]
        G --> T[Tickets: acceptance criteria, file paths,<br/>depends_on, role, ui/api/data/cross-cutting spec]
        HA --> T
    end

    T -->|factory.py add| L[(SQLite ledger<br/>PENDING)]

    subgraph RUN["Runner: factory.py, no AI"]
        L --> S{select_tickets<br/>not held? deps MERGED?<br/>no path overlap? fewer than 2 running?}
        S -- no --> WT[Wait, with reason shown]
        S -- yes --> WK[New Git worktree + branch<br/>state RUNNING]
    end

    WK --> B

    subgraph BUILD["Builder: one per ticket, up to 2 at once"]
        B[builder_routine / complex / critical<br/>TDD skill, declared paths only<br/>no subagents, commits or pushes]
    end

    B --> SC[Runner: scope checks, one commit<br/>state REVIEWING]
    SC --> LS[Choose review lenses from the diff:<br/>standards + spec always,<br/>specialists if paths match]

    subgraph VERIFY["Per lens, 2 at a time"]
        LS --> CC[Independent cold clone of the candidate]
        CC --> CK[Runner runs checks: named tests,<br/>minimum count, negative control]
        CK --> RV[Fresh reviewer agent<br/>verdict + acceptance criteria → test IDs]
    end

    RV --> AG{All lenses PASS?}
    AG -- no --> BL[BLOCKED]
    AG -- yes --> RK{Risk assessor configured?}
    RK -- no --> RD[READY]
    RK -- yes --> RA[Independent risk assessor]
    RA -- low/medium --> RD
    RA -- high/critical --> AH[AWAITING_HUMAN] -->|factory.py approve| RD

    BL --> CL{repair_policy.auto on and<br/>every finding routine?}
    CL -- yes --> WK
    CL -- no --> MR[Human decides]
    MR -->|factory.py repair, manual<br/>max 3 attempts in total| WK
    RD -->|factory.py publish| PR[Draft PR via gh]
    PR --> CI{GitHub Actions}
    CI -- failed, allowlisted workflow --> BL
    CI -- passes --> HM[Human reviews and merges]
    HM --> MG[MERGED, detected from Git history<br/>dependent tickets can now start]
    MG --> S
    MG --> DR[EGM drift report]
```

Which risk levels need a human is set by `human_review_levels` in the review
policy; the chart shows the example policy's high/critical setting.

## Autopilot and automatic repair

Two features drive repairs without an operator typing each command:

- **`repair_policy.auto`** is the one switch for repairing review findings
  without a person. It works inside `run --execute`: it repairs only reviews whose
  findings a deterministic classifier finds all routine, with a narrow fix-only
  prompt that starts from the prior candidate, and stops early if the same
  findings come back.
- **`autopilot`** ([AUTOPILOT.md](AUTOPILOT.md)) is a supervised loop around the
  same `factory.py` subcommands. It calls `run` (so routine findings are repaired
  there), retries other failures once per distinct error, and can publish drafts.
  It never starts a repair itself: every other ticket with review findings goes
  to its inbox. An optional committed `approval_policy` lets the controller sign
  off low or medium risk gates. It never merges.

Repairs draw on the shared attempt budget (at most three attempts per ticket),
and every repaired candidate goes through every check, review and risk gate again.
Repaired candidates are never published automatically or signed off by the
approval policy.

## Ticket states

PENDING → RUNNING → REVIEWING → BLOCKED, AWAITING_HUMAN or READY → draft PR →
MERGED (after a human merge). REJECTED ends a candidate. Any failing or
inconclusive stage blocks the ticket, and a new candidate discards earlier
evidence.

People still make the decisions that matter: approving the design, approving
high-risk candidates, starting repairs, and merging.

The integration suite uses deterministic fake agents. It validates
coordination and failure handling, not the quality of real Claude or Codex
output.
