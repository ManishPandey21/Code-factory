# Control Plane: flow, agents and dashboard design

This document covers four things:

1. How Code Factory works today, end to end.
2. How the common six-agent "AI code factory" model maps onto it, and where it differs.
3. The design of the Control Plane web dashboard in `control-plane/`.
4. How to run that dashboard.

The Control Plane is **read-only**. It reads the ledger through the factory's loopback API. Every decision, such as approving, rejecting or holding a ticket, is an exact `factory.py` command. The operator copies that command and runs it, and the factory re-checks the head, risk digest and hold version when it runs. Nothing in the browser can change the ledger.

## 1. The flow as built

```mermaid
flowchart TD
  H([Human: intent]) --> C[Coordinator session<br/>grill → spec → tickets]
  C -->|factory.py add| L[(Ledger<br/>SQLite, append-only events)]
  L --> AP{{Autopilot<br/>bounded rounds / steps / minutes}}
  AP -->|factory.py run| B[Builder agent<br/>own git worktree]
  B --> V[Controller: cold-checkout checks<br/>+ negative controls]
  V --> R[Review lenses<br/>standards · spec · specialists]
  R -->|CHANGES_REQUIRED, all routine,<br/>repair_policy.auto| RP[Automatic repair<br/>max 3 attempts, loop detector]
  R -. CHANGES_REQUIRED, needs a person .-> INBOX
  RP --> B
  R -->|PASS| RA[Risk assessor]
  RA -->|low / below threshold| READY[READY]
  RA -->|needs human| AH[AWAITING_HUMAN]
  AH -->|standing approval_policy allows| READY
  AH -->|policy declines| G[[Human Gate]]
  G -->|approve| READY
  G -->|reject| X[REJECTED → coordinator re-plans]
  G -->|escalate = hold| HOLD[Held until released]
  READY -->|factory.py publish| PR[Draft PR]
  PR --> M([Human merges and deploys])
  V -. failure, same fingerprint twice .-> INBOX[[Inbox: diagnose]]
  RP -. repair loop or attempts exhausted .-> INBOX
```

Every arrow into or out of the ledger is a recorded event with a sequence number. Autopilot keeps a separate journal (`<git-common-dir>/infra-factory/autopilot/journal.jsonl`) recording each plan, step and stop decision.

## 2. Agents: the six-role model against Code Factory

| Role in the common model | In Code Factory | Agent or code? | Skill |
|---|---|---|---|
| **Orchestrator (Foreman)** | The coordinator session runs the human conversation. `autopilot` runs the loop. The controller (`factory.py`) owns state transitions, locks and the ledger. | Session (LLM) + deterministic Python | `factory-orchestrator` |
| **Planner / Architect** | The coordinator session uses the grill, spec and tickets skills (see `docs/EGM_WORKFLOW.md`). Its output is tickets with acceptance criteria, paths and `depends_on`, which together form the task graph. For a goal, the `planner` command proposes tickets instead; each proposal waits for the owner in the Human Gate (see `docs/AUTOPILOT.md`). | LLM session; `planner` LLM CLI agent (read-only, no shell) | `factory-planner` |
| **Developer (Builder)** | The configured `builder` command, run in a dedicated git worktree per ticket. At most two tickets run concurrently. | LLM CLI agent | `factory-builder-backend` or `factory-builder-frontend` by ticket role (critical: both), plus the primary TDD skill |
| **QA / Reviewer** | Independent review lenses (`standards`, `spec`, plus diff-selected specialists such as `security`) and a separate risk assessor. A `CHANGES_REQUIRED` verdict returns findings to the builder as data, never as instructions. | LLM CLI agents, each with a different prompt | `factory-reviewer` |
| **Tester** | The controller itself. It runs the declared checks in a cold checkout, then runs them again with a planted defect (a negative control) to prove the tests can detect it. Builders get the Tester skill so the tests they write count as evidence. | Deterministic, not an LLM | `factory-tester` (in every builder run) |
| **DevOps / Deploy** | `publish` opens a **draft** PR only. A human merges and deploys. | Deterministic, human-gated | `factory-devops` |

### How agents get their skills

The skills live in `skills/<name>/SKILL.md`, with thin entry points in `.claude/skills/` and `.agents/skills/`.

- **Coordinator skills** (`factory-orchestrator`, `factory-planner`, `factory-devops`) are ordinary skills the coordinator session loads when the task calls for them.
- **Leaf skills** (`factory-builder-backend`, `factory-builder-frontend`, `factory-tester`, `factory-reviewer`) are marked `disable-model-invocation`, so the coordinator never loads them by accident. `configure.py` records them in each agent's command as `role_skills`. The factory puts their text into the agent's prompt, because an agent CLI may refuse to read files outside its worktree. Their files are pinned with the other trusted tools: changing one revokes verification.
- **Builder tools.** Builders get read-only access to their skill folders and may run only the granted shell commands: the project's test runner (`--builder-command`, default derived from the checks) and read-only git (`git status`, `diff`, `log`, `show`). For Claude this becomes `--allowedTools` rules. Shells, `-c`/`-e` code flags, pipes, redirection and quotes are never granted. A retry also gets the tail of the failing check log in its prompt.
- Running the test runner lets a builder execute the code it writes. The controller's own checks already do that on the same machine, so this adds no new trust; worktrees are not a security sandbox.

**Subagents.** The subagent budget is 0. Builders and reviewers do not spawn their own agents. Agents share work only through the ledger and git, never through each other's context.

### Deliberate differences from the six-agent model

The differences that matter:

- **The Tester is not an LLM, and it does not loop until 100% pass.** Attempts are bounded at three. Only review findings a deterministic classifier finds routine are repaired without a person, and only with `repair_policy.auto`; every other review finding goes to the inbox with the exact command. A repeated failure fingerprint or repeated review findings also stop the loop and go to the inbox. An unbounded fix-until-green loop is how agents learn to delete tests.
- **There is no auto-merge, deploy, self-heal or rollback.** Merge and deploy are human acts. Adding them would need the blockers in `docs/AUDIT.md` closed first.
- **Approval can be automatic only under a standing policy a human wrote** (`approval_policy`; see `docs/AUTOPILOT.md`). The policy is limited to low or medium risk. It never covers critical-role tickets, repaired candidates or protected paths, and every use is recorded as `decided_by: policy`.

## 3. Dashboard design

### Information architecture

A **left sidebar** lists the five views. A thin top status bar shows the heartbeat. The sidebar was chosen over top navigation because an operator console is open all day: persistent labels plus a live badge on the Human Gate count beat saving 220 px. Top navigation would also hide that badge behind a menu on narrow screens.

| View | Route | Status |
|---|---|---|
| **Factory Floor** | `/floor` (home) | **Built** |
| **Assembly Line (DAG)** | `/line` | **Built** |
| **Human Gate** | `/gate` | **Built** |
| **Agents & Sandboxes** | `/agents` | **Built** |
| **Ledger & Audit** | `/ledger` | **Built** |

All five views are built. Where a figure is not recorded, a view says so on screen and names the missing source; none shows fake data.

### Folder layout

```
control-plane/
├─ app/                 routes only: one page.tsx per view, the layout, and the BFF proxy (GET, plus POST for model logins)
├─ features/            one folder per view, holding its components, helpers and tests
│  ├─ human-gate/       /gate
│  ├─ factory-floor/    /floor
│  ├─ assembly-line/    /line
│  ├─ ledger/           /ledger
│  ├─ agents/           /agents
│  └─ settings/         /settings (model logins)
├─ components/
│  ├─ ui/               shared primitives (shadcn conventions)
│  └─ shell/            providers, sidebar, status bar
└─ lib/                 the API client (api.ts), response types (types.ts), their runtime checks
                        (schemas.ts, validate.ts, fixtures/api/) and utils
```

A page imports its feature from `@/features/<feature>/`. A feature may import from
`components/`, `lib/` and its own folder. One feature does not import from another: what two
features share moves to `components/` or `lib/`. See
[ADR 007](decisions/ADR-007-console-feature-folders.md).

### Component tree

```
app/layout.tsx
├─ Providers (TanStack QueryClient)
├─ Sidebar (views, Human Gate count badge)
└─ app/gate/page.tsx
   ├─ StatusBar (controller + autopilot heartbeat, API-unreachable state)
   └─ HumanGate (selection, J/K/A/R/E keys, dialog state)
      ├─ GateQueue → GateQueueItem (priority bar P0–P3, category icon, risk/role/attempt badges)
      ├─ GoalGateDetail (proposal:<id> and goal:<id> items, useGoal → /api/goal)
      │  ├─ why it waits · goal (objective, AC, paths, planner runs, tickets) · exact commands
      │  ├─ proposal: proposed ticket · rationale + expandable derived_from rows · tickets it replaces · ticket JSON
      │  └─ action bar: Approve plan · Reject with note | Close goal · Reopen · Replan · Abandon → DecisionDialog
      └─ GateDetail (per ticket, useTicket)
         ├─ header (id, title, state, head, draft PR link)
         ├─ JustificationPane (left: why it waits, intent + AC, review lenses + findings,
         │                     autopilot decisions, ledger trail)
         ├─ EvidencePane (right, tabs)
         │  ├─ DiffViewer (sticky file headers, +/- tinting, truncation notice)
         │  ├─ ChecksTable (per check: candidate result + negative control)
         │  ├─ RiskReport (level, rationale, digest, head)
         │  └─ Logs (builder / risk / review log tails)
         ├─ action bar: Approve & resume · Reject & reroute to planner · Escalate to senior engineer
         └─ ActionDialog (snapshot on open; reviewer, note, explicit confirmation → copyable command)
```

Primitives in `components/ui/` follow shadcn conventions (Radix Dialog and Tabs, `cva` variants). The colours are semantic tokens defined in `app/globals.css`:

| Colour | Hex | Meaning |
|---|---|---|
| amber | `gate` | blocked or waiting on a human |
| emerald | `ok` | success |
| rose | `fail` | failure |
| sky | `live` | in progress |

The surfaces use zinc tones.

### Factory Floor

`/api/floor?window=3600|86400|604800` derives every figure from ledger **state changes**: an event whose state differs from that ticket's previous event. Holds and repair receipts are not state changes, so they never count. The page shows:

- **Waiting on you** (the hero figure): the Human Gate count, plus how long the oldest risk decision has waited. It links to the gate.
- **Heartbeat:** the controller and autopilot locks, autopilot's last stop reason, and when the ledger last changed.
- **Tiles:**
  - tickets that reached READY, and how many of them did so on the first pass (never BLOCKED before);
  - median intent → READY (from `add` to the first READY);
  - distinct tickets blocked or rejected;
  - median human decision time (AWAITING_HUMAN to the next state);
  - merges, and median READY → merge.

  A median with no samples shows a dash, never zero.
- **Pipeline outcomes:** stacked columns per bucket (5 min, 1 h or 6 h) of changes into READY/MERGED, into AWAITING_HUMAN, and into BLOCKED/REJECTED. Each column has a hover tooltip, and a **Table** toggle shows the same numbers as rows.
- **Open work now:** a segmented bar of open tickets: in progress, ready, waiting on you (including held tickets), blocked, pending.
- **Recent state changes:** the last 14 transitions.
- **Not instrumented:** token cost and sandbox CPU/RAM appear as dashed tiles that say they are not recorded.

The chart colours are separate tokens (`--color-chart-*` in `globals.css`). They were checked with a palette validator against the panel surface, and every check passes except one. The amber and rose stay slightly too close for colour-blind readers (ΔE 7.7, inside the allowed band), so the charts also separate them with a legend, 2px gaps, labels and the table view.

### Ledger & Audit

`/api/audit` returns ledger events newest first, 100 per page, paged with a `before` cursor. It filters by free text (summaries, payloads, titles), ticket, event type and agent. Each event is labelled with three fields derived from its recorded fields:

- **Event type:** add, routing, dispatch, candidate, review, approve, hold, release, repair, retry, recover, merge, superseded, link_issue or transition.
- **Agent:** coordinator, controller, builder, the reviewer lenses, the standing policy, a named human reviewer, the operator, or git for merges detected from ancestry.
- **Payload summary.**

List pages replace the large nested review and checks payloads with their size. Expanding a row fetches that one event in full (`/api/audit?sequence=N`), with nested JSON decoded.

**Integrity, stated honestly.** Every ledger event is hash-chained (`ledger_chain.py`). Each event's entry in `event_chain` stores the previous event's hash and its own: SHA-256 over the previous hash, sequence, ticket, state, time and the exact stored payload. The hash is written in the same transaction as the event, after the insert has taken SQLite's write lock, so concurrent writers cannot interleave. Events from before the chain existed are sealed in order on the first new write, and the view counts them as backfilled. The chain vouches for their content at adoption time, not at the time they were written.

The view runs five checks:

- **the hash chain:** recomputed in full. An edited, deleted or inserted event, or an event written outside the factory, breaks it and names the sequence;
- sequence numbers contiguous up to SQLite's AUTOINCREMENT high-water mark, so deleted events show, even at the end;
- timestamps that never step back;
- every ticket's state equal to its last event's state, so changes made without an event show;
- every ticket has an `add` event.

**What the chain cannot do on its own.** It lives in the same file it protects. Someone who can write that file could rewrite an event and recompute every later hash, or cut off the newest events. To rule that out, copy the **chain head** (`SEQUENCE:HASH`, with the copy button or from `factory.py ledger-verify`), keep it outside the ledger (a ticket comment, a commit message, a notes file), and later run:

`publish` does this for you: every draft PR it creates carries the chain head at that moment, with the command to check it. Publication also refuses to push when the chain is broken, so evidence from a tampered ledger never leaves the machine. Anyone with the PR can later run:

```bash
python3 factory.py ledger-verify --repo PATH --expect SEQUENCE:HASH
```

`ledger-verify` reports one of four statuses:

- **sealed:** the chain verifies.
- **empty:** there are no events yet.
- **unsealed:** a ledger from before the chain that has not been written since. Edits are not yet detectable, and the page shows this as an amber warning. The next recorded event (for example a hold and release) seals it. Deleting the whole `event_chain` table also looks like this, so do not treat amber as passing.
- **broken:** the chain fails. This includes a chain table that exists but has been emptied.

It exits 1 and names the problem if the chain is broken, or if the saved head no longer matches or lies past the current head. The tests edit, delete, insert, fully re-hash and truncate rows to pin each case.

**Worktrees.** `/api/worktrees` compares each ticket's recorded worktree with what `git worktree list` and the filesystem hold now. Statuses:

- **Active:** RUNNING or REVIEWING.
- **Clean:** the worktree matches the recorded candidate.
- **Dirty:** files changed since the candidate was recorded; the count is shown.
- **Drifted:** HEAD differs from the recorded candidate.
- **Missing:** the factory never removes worktrees, so something else did.
- **Prunable.**

Worktrees from earlier attempts are attributed to their ticket through the branch recorded in each dispatch event. Anything left over is listed as not in the ledger.

```
app/ledger/page.tsx
├─ AuditLog (useAudit: infinite pages; ?ticket= deep link; debounced search; facet selects)
│  ├─ IntegrityStrip (hash chain + four checks, chain head with copy as SEQUENCE:HASH, what the chain cannot catch)
│  └─ Row × n → Payload (useAuditEvent: one event, decoded on expand)
└─ WorktreePanel (useWorktrees: status, branch, head vs ledger, changed files, earlier attempts, orphans)
```

### Assembly Line

`/api/graph` returns every ticket with its `goal` (or null), plus `goals` (state, objective, planner runs, ticket and proposal ids) and `proposals` (the proposals still waiting on the owner, with their own layer and `depends_on`). Edges into a proposal are marked `proposed`. For each ticket the graph gives:

- its longest-path **layer**;
- its `depends_on` edges, marked `met` only when the upstream ticket is **MERGED** (the same rule `dispatch.py` uses);
- its review verdicts;
- its **holder**: who has the ticket right now. That is You (in the Human Gate queue or held), Builder (RUNNING), Reviewers (REVIEWING), Controller (PENDING, waiting to dispatch or on a merge) or Autopilot (BLOCKED with a retry or automatic repair left, or READY to publish). A ticket whose review findings need a person is in the Human Gate queue, so You hold it.

When the ledger has goals, the view draws one lane per goal: a header with the goal's id, state, objective, ticket and proposal counts and planner runs, then that goal's tickets and pending proposals. Tickets without a goal follow in their own lane. Proposals are drawn as **dashed amber cards** joined by dotted amber edges; they are not tickets until approved, and clicking one opens it in the Human Gate (`/gate?ticket=proposal:ID`). A goal waiting for confirmation links to the Human Gate the same way.

The view lays the graph out left to right with one barycentre pass to reduce crossings. Edges that skip a layer route through the gap between rows instead of through the nodes in between.

Node colours:

| Colour | Phase | Ledger states |
|---|---|---|
| Gray | Pending | PENDING |
| Blue, pulsing | In progress | RUNNING, REVIEWING (the pulse is off for reduced motion) |
| Amber | Blocked | AWAITING_HUMAN, BLOCKED, or held |
| Green | Done | READY, MERGED |
| Red | Failed | REJECTED |

Phase chips filter the graph, and a search box finds tickets by id or title. Selecting a node highlights its full lineage (everything upstream and downstream) and opens a side panel with four tabs:

- **Ledger**: the ticket's ledger events, with their recorded details.
- **Prompt & output**: `builder-prompt.txt` and the tail of `builder.log`.
- **Logs**: risk and review logs.
- **Agents**: every agent that worked on the ticket, with each lens's verdict.

When the ticket is waiting on you, the panel links to the Human Gate (`/gate?ticket=ID`). Esc closes the panel.

```
app/line/page.tsx
└─ AssemblyLine (useGraph; phase filter, search, selection, lineage)
   ├─ GoalHeader × goal (one lane per goal, then tickets without a goal)
   ├─ DagCanvas (layout.ts; relayer per lane; SVG edges, NodeCard × n, ProposalCard × n)
   │  ├─ NodeCard (phase colour, state, holder avatar, verdict dots, attempts)
   │  └─ ProposalCard (dashed; links to the proposal in the Human Gate)
   └─ TicketDrawer (useTicket; holder, dependencies, Ledger / Prompt & output / Logs / Agents tabs)
```

### Goals and proposals in the Human Gate

The queue also lists decisions that are not tickets. Their `subject` is `proposal:<id>` or `goal:<id>`, and the detail view reads `/api/goal` instead of `/api/ticket`:

| Category | Priority | Detail view shows | Commands |
|---|---|---|---|
| Plan approval | high (P1) | the proposed ticket, the planner's rationale, each `derived_from` reference, expandable to the exact row it names (an asset's kind, name, path, source, status and ticket; an exploration row's ticket, attempt, outcome, verdict, fingerprint and summary; a ticket's title, state and goal with a link to Ledger & Audit; "not found" for an id the ledger does not hold), resolved by `/api/goal` as `derived` on each proposal, any BLOCKED or REJECTED ticket it supersedes with that ticket's last error, and the ticket JSON | `factory.py proposal approve --id P --reviewer "NAME" --note "..."`, `factory.py proposal reject --id P --reviewer "NAME" --note "..."` |
| Confirm goal complete | normal (P3) | the planner's completion rationale, the goal's acceptance criteria and its tickets | `factory.py goal close --goal G --reviewer "NAME" --note "..."`, `goal reopen`, `goal abandon` |
| Planner failure | high (P1) | the failed run and its error; the planner runs again only after the goal changes | `factory.py goal replan --goal G --reviewer "NAME" --note "..."` (add `--extra-runs N` when the budget is spent), `goal abandon` |
| Planner idle | normal (P3) | an OPEN goal the planner will not plan again by itself: the last run's outcome (proposed and invalid counts with the first reason, an ignored `complete`), or a spent budget | `factory.py goal replan --goal G --reviewer "NAME" --note "..."` (with `--extra-runs N` when the budget is spent), `goal abandon` |
| Planner failure (planner unavailable) | high (P1) | why no planner can run (no `commands.planner`, unreadable skill); autopilot skips the planner and keeps building tickets | `configure.py --route planner=PROVIDER:MODEL:EFFORT`, or `goal abandon` |

Every command shown includes `--repo`. The dialog fills in the reviewer and note; nothing in the console, autopilot or `policy-approve` can make these decisions.

### What each button does

| Button | Command shown | Effect |
|---|---|---|
| Approve & resume | `factory.py approve --ticket --head --risk-digest --reviewer --note` | AWAITING_HUMAN → READY. The approval is refused if the head or the assessment has changed since it was shown. |
| Reject & reroute to planner | `factory.py reject --ticket --expect-head --reason` | The ticket becomes REJECTED and your reason is recorded in the ledger. The reject is refused if the head has changed since it was shown. The coordinator then writes a superseding ticket using your reason. |
| Escalate to senior engineer | `factory.py hold --ticket --hold-version --reason "Escalated to senior engineer: …"` | Autopilot skips the ticket until the hold is released. |

A button is disabled when the API offers no matching command for the ticket's current state.

The dialog is bound to what you reviewed. When it opens it takes a snapshot of the candidate: the head, the risk digest, the hold version and the command template. The copyable command is always rendered from that snapshot, never from a later refresh. If a refresh changes a field the action depends on (approve: head or risk digest; reject: head; escalate: hold version), the dialog clears your confirmation, hides the command and shows **Candidate changed — review again**. **Review again** takes a new snapshot of the live candidate, and you confirm afresh.

The queue selects by decision, not by ticket. Each item carries a `key` (`<ticket>:<need>`, unique within one `/api/queue` response), so a ticket with two open decisions (for example an open context breaker and a human risk review) shows two rows that select, open and navigate with J/K independently. `/gate?ticket=ID` preselects that ticket's first item.

### Agents & Sandboxes

The factory has no long-lived agent processes to watch. Each builder, risk assessor and review lens is a single CLI invocation in a git worktree, and it leaves files in `logs/<worktree>/`: a prompt, an output log and (when it finished) a result JSON. `/api/runs` rebuilds the run history from those retained files:

- **Mapping to tickets:** a log directory belongs to a ticket when its name matches a branch from that ticket's RUNNING events or its current worktree. Earlier attempts therefore keep their runs.
- **Timing:** start is the prompt file's modification time; finish is the newest file time once a result exists. The UI states this source, and bars have a minimum width with the real duration in the tooltip.
- **Status:** *finished* when a result exists; *running* when it is the ticket's current attempt and the ticket is in that phase (building or reviewing); otherwise *no result* (interrupted, or killed before writing one).
- **Agent:** the builder key from routing, the reviewer key for each lens, or `risk_assessor`.
- **Safety:** symlinks are skipped. `/api/run-log?dir=&run=&kind=log|prompt|result` validates names, refuses any path that does not resolve directly under the logs directory, and returns at most the last 64 KB.

The page shows:

- **Planner:** when `commands.planner` is configured or the ledger has planner runs, the roster shows a planner card. Its runs come from the `planner_run` and `planner_failed` goal events (`/api/agents` → `runs`: goal, run number, time, outcome, error, proposals made), not from log directories: the card lists the run count, failures, the goals it served and the latest runs.
- **Agent roster:** one card per configured builder, review lens and the risk assessor, with its command and model, what it works on now, run count and median duration, tickets served, last run and a verdict tally. A strip below shows the controller and autopilot (deterministic, not LLMs) and the subagent budget of 0.
- **Agent runs:** a Gantt-style timeline with one lane per agent, coloured by outcome (passed, waiting on a human, failed or changes required, running, no result), with a **Table** toggle.
- **Sandbox console:** the selected run's output log, prompt and result. It polls every 1.5 s while the run is live and follows the tail.
- **Factory commands:** recent `factory.py` invocations from the usage trace, paired start/finish, with outcome and duration. A start with no finish is *running* only if its process is still alive.

```
app/agents/page.tsx
└─ AgentsView (useAgents, useRuns; selected run)
   ├─ AgentRoster → AgentCard · controller/autopilot strip
   ├─ RunTimeline (SVG lanes, tooltip) | runs table
   ├─ SandboxConsole (useRunLog; Output log / Prompt / Result, live tail)
   └─ Factory commands (usage trace)
```

Sandbox CPU/RAM and per-tool-call traces are still not recorded, and the page says so.

### State management

- **Polling with TanStack Query, not WebSockets.** The factory API is a stdlib Python server bound to loopback, and the ledger changes only when a command runs, a few times a minute at most. Polling every 3 s (queue and snapshot) and every 6 s (ticket detail) is cheap, survives server restarts, and keeps the Python side dependency-free. Server-sent events from the ledger cursor would be the next step if latency ever matters.
- **A BFF proxy** (`app/api/factory/[...path]/route.ts`) is GET-only and allowlists `snapshot`, `agents`, `queue`, `ticket`, `goal`, `goals`, `graph`, `floor`, `audit`, `worktrees`, `runs` and `run-log`. The browser never reaches the factory port directly, and the factory's Host and Origin checks stay intact.
- **When the API is unreachable,** the last good data stays on screen and the status bar turns rose with "showing last data".
- **Every response is checked before a component sees it.** `lib/schemas.ts` has one check per endpoint, built from the small helpers in `lib/validate.ts` (no new dependency). A check names every field of its type in `lib/types.ts`, and the compiler refuses one that leaves a field out. Extra fields and new enum values pass, so a newer factory still renders. What an agent wrote (an INVALID planner proposal, a failed review's acceptance tests) is checked leniently: a field of the wrong type is left out rather than failing the screen. A missing field, a wrong type or a non-array where an array belongs raises an `ApiShapeError` that names the endpoint and the field. The status bar then reads "Unexpected API response · ENDPOINT", with the full message on hover, and the last good data stays on screen. A response with the wrong shape is not retried at once.
- **The checks are tested against real responses.** `tests/test_console_contract.py` runs the factory, fetches each endpoint through the loopback HTTP routes and records the responses in `control-plane/lib/fixtures/api/`. `lib/schemas.test.ts` runs every check against them. The Python test fails when a field's path or JSON type no longer matches the recorded files: update `lib/types.ts` and `lib/schemas.ts`, then regenerate with `UPDATE_CONSOLE_FIXTURES=1 python -m unittest discover -s tests -p test_console_contract.py`.
- **Local state** covers only the selection (an item `key`), the open dialog with its snapshot of the reviewed candidate, and the reviewer name (saved in `localStorage`).

### Data the factory does not record yet

The following are absent from the ledger, so the dashboard shows them as *not instrumented* and never estimates them:

- token burn and cost
- sandbox CPU and RAM
- per-tool-call traces

`/api/agents` and `/api/ticket` list these gaps in `not_instrumented`.

## 4. Running it

```bash
python3 factory.py dashboard --repo /path/to/repo --port 8765
```

```bash
cd control-plane && npm ci --ignore-scripts && npm run build && npm start
```

Then open <http://127.0.0.1:3100>. Set `FACTORY_API_URL` if the factory API runs on a port other than 8765.

The console's component tests (Vitest, Testing Library, jsdom; `vitest.config.mts`) cover the decision flows: the dialog's snapshot and refresh handling, and key-based queue selection.

```bash
cd control-plane && npm ci --ignore-scripts && npm test && npm run typecheck
```

The console serves diffs, prompts and agent logs, so it stays local in the same way as the factory API. `npm start` and `npm run dev` bind to 127.0.0.1 only. The proxy also answers only requests whose Host is a loopback name (`127.0.0.1`, `localhost`, `[::1]`) and that are not cross-site, so a LAN peer or a DNS-rebinding page gets 403 even if someone starts Next on another interface. To reach it from another machine, use an SSH tunnel rather than binding it wider.

### Model logins (Settings)

The console's **Settings** view, and `/settings` on the built-in dashboard (`factory.py dashboard`), save the
key or token the planner, builders and reviewers use, so a run no longer needs `export CLAUDE_CODE_OAUTH_TOKEN`
in the terminal that starts it. This was the fix for agents failing with "Not logged in" on macOS, where the
Claude CLI keeps its claude.ai login in the Keychain and a fresh reviewer profile cannot read it.

| Provider | Type | Becomes | Where to get it |
|---|---|---|---|
| Claude | Setup token | `CLAUDE_CODE_OAUTH_TOKEN` | `claude setup-token` (uses a Pro, Max, Team or Enterprise subscription) |
| Claude | Console API key | `ANTHROPIC_API_KEY` | Claude Console; billed to that organization |
| Codex | OpenAI API key | `CODEX_API_KEY` | OpenAI platform; `codex exec` reads this name. A ChatGPT sign-in stays in `~/.codex/auth.json` and needs nothing here |

- Each provider holds one saved login; saving another replaces it, so the Claude CLI's own order (an API key
  beats a setup token) never picks one you did not mean.
- `agent_bridge.py` puts the saved login into the run's environment only when none of that provider's login
  variables is already set: an exported variable always wins. The run log names the variable it used, never the value.
- The file is `~/.config/code-factory/credentials.json` (`$XDG_CONFIG_HOME`, `%APPDATA%\code-factory\` on
  Windows, or `CODE_FACTORY_CREDENTIALS`), mode 0600 in a 0700 folder, outside every repository. Any process
  running as your user can read it, as it can read `~/.claude/.credentials.json`.
- `POST /api/credentials` is the API's only write. It answers loopback hosts only, refuses another site's Origin
  or `Sec-Fetch-Site`, and needs a JSON body with the page's own `X-Factory-Write: 1` header, which a cross-site
  page cannot send without a CORS preflight the server never grants. No response contains a saved value, and
  nothing is written to the ledger.

Screenshots taken against a demo ledger are in `control-plane/docs/screenshots/`.
