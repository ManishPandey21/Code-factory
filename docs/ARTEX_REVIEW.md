# ARTEX review: security audit, how it works, and what Code-factory can adopt

17 December 2026. Source reviewed: [BaaRai/ARTEX](https://github.com/BaaRai/ARTEX) at
commit `9c5069c` (main), plus its agent framework `github.com/BaaRai/Norma v0.4.14`.
ARTEX is a self-hosted, LLM-driven penetration-testing platform (Go server, embedded
Next.js UI, PostgreSQL, Docker sandboxes). No ARTEX code is copied into Code-factory;
only ideas are borrowed, as with the [Machinist review](MACHINIST_REVIEW.md).

## 1. Backdoor / supply-chain audit

Method: read-only review of the whole tree (~2,100 files) in four independent sweeps:
install scripts + containers + CI + dependency manifests; all Go and SQL code (~511
non-test files, ~181k lines); web UI, browser extension, Python service, skill and
knowledge prompts; and the out-of-tree Norma framework. Nothing was executed before
the audit finished. The Norma module downloaded through the Go proxy matched ARTEX's
`go.sum` (`h1:MzJpsiBmbIofBSamk8YM5bZW9RPfXSvX6tyV4QK6iRc=`) and was byte-identical to
the `v0.4.14` tag that was audited.

**Verdict: no backdoor indicators found.** No hidden accounts or auth bypasses, no
hard-coded secrets, no fixed exfiltration destinations, no fetch-and-execute or
self-update code, no obfuscated payloads, no hidden prompt injection in skills.
Supply-chain hygiene is above average: base images pinned by digest, GitHub Actions
pinned by SHA, downloaded binaries checked against SHA-256, `--require-hashes` for
pip, `npm ci --ignore-scripts`.

Verified by hand after install: unauthenticated and bad-token API calls return 401;
the first admin claim needs a one-time setup token printed only to the console; the
server refused to start when its agent-isolation self-test failed (fail-closed).

Risky by design (expected for a pentest tool, but know them before deploying):

| Item | Why it matters |
|---|---|
| `artex-runner` mounts the Docker socket | A compromised runner is root on the host. It is token-authenticated and capability-dropped. |
| Runner listens on `:8789` on all interfaces | Must not be reachable from untrusted networks. |
| Browser extension has `<all_urls>` + `debugger` | Captures cookies/auth headers from any tab you start it on; use a dedicated browser profile. |
| `install.sh` may run `curl https://get.docker.com \| sh` with sudo | Only if Docker is missing and you answer yes. |
| `ARTEX_SANDBOX=off` / `ARTEX_ALLOW_UNISOLATED=1` | Removes the real security boundary; see Norma note below. |
| `.env.example` ships `POSTGRES_PASSWORD=change-me-please` | `install.sh` replaces it; manual copies keep it. Postgres is not published. |
| Out-of-tree third-party code | Norma fork (audited here), `1013503897/jadx-headless-mcp` jar and `biniamfd/ghidra-headless-rest` image (both hash/digest pinned, optional, not audited). |

**Norma permission-layer caveat.** Norma's own approval gate can be skipped by tools
that declare themselves safe: the interactive PTY shell tools (`shell_open`/`shell_send`)
self-approve, `ExecuteExtraTool` runs deferred tools without asking the inner tool,
subagents do not inherit deny rules, and web search counts as read-only. This looks
like design debt, not malice. ARTEX compensates: in its default `ARTEX_SANDBOX=required`
mode it substitutes sandboxed shell tools (opt-in), unwraps `ExecuteExtraTool` in its
own guards, and treats the OS/container sandbox as the real boundary. Lesson for
Code-factory: an LLM framework's permission prompt is a soft gate; enforcement has to
live in the deterministic controller and the OS.

## 2. How ARTEX works

Installed locally from source in a disposable container (Go 1.26 binary with embedded
UI, PostgreSQL 16). Docker was unavailable, so the sandbox runner was down and no LLM
key was configured: the server, auth, setup flow, UI and agent roster were exercised;
autonomous task execution was not.

Eight agent roles: **goals** (decomposer), **planner**, **worker**, **mainagent**
(human interface), **auto** (platform ops), **pentest** (solo), **reporter**, **retester**.

The closed loop:

1. **Goal decomposition.** The goal text is turned into independently verifiable
   deliverables via a structured `set_goals` tool call (one strict retry, then a hard
   error). Explicit operator constraints (allow/deny) and minimal scope are extracted
   first, written self-contained so they survive out of context.
2. **Event-driven planner.** Any graph change wakes the planner (debounced). It reads
   the situation and dispatches *0..N* intents; most wake-ups dispatch nothing, and "no
   new direction" means done. A per-task todo list keeps ordered chains across wake-ups;
   a step is dispatched only when its prerequisite facts exist.
3. **Workers.** Each claims exactly one intent, executes it with real tools in a
   sandbox, writes facts/findings back, and stops. Workers can search each other's traces.
4. **Two graphs + anchors.** An exploration graph (goal → intent → fact → finding)
   records *what was tried and why*; an asset graph records *what exists*. Anchors link
   them, which yields coverage.
5. **Proof gate.** A finding is `verified` only when bound to captured request/response
   evidence with verbatim quotes. `prove_goal` closes a goal; a retester re-runs findings
   independently.
6. **Brakes.** Approval gate with argv-prefix rules and `decided_by` audit; scope and
   target gates; token/turn budgets per task and per intent with a wrap-up reserve
   (never start work the remaining budget cannot finish); a fail-loop detector (same
   tool + same input + same error three times ⇒ stop and hand off via `ask_operator`);
   duplicate-intent suppression; nonce-framed untrusted tool output.
7. **Turbo mode.** Per-task switch that auto-accepts routine approvals (recorded as
   `decided_by: turbo`), while deny-rule matches and persistent changes (new tools,
   MCP servers, skills) still wait for a human.
8. **Learning, carefully.** Evidence-gated lessons (`off|shadow|inject`): a lesson needs a
   cue, an action and evidence rows from confirmed/rejected findings; it is retracted
   when the evidence is reversed; injected as "prior outcomes, not instructions". The
   RSI contract forbids self-modification of gates, scope checks, injection defences and
   tool allowlists, and requires owner approval for any prompt adoption.

## 3. How ARTEX assigns and shares work

**Assignment is pull-based, from one producer.** Only the planner creates work
(`add_intent`: a one-sentence direction, target asset ids, the fact/finding ids it is
derived from, a 0–10 priority and an optional `not_before`). The main agent and the
operator influence it indirectly through hints, which the planner reads on its next
wake-up. A per-task pool of worker loops (concurrency is a setting; three by default
here) each repeatedly takes the next item from the *ready frontier*: open intents
whose `not_before` is due, ordered by priority then age. A claim is one atomic
compare-and-set (`state open → running`) that also issues a random claim token and
starts a heartbeat lease. Every result write is fenced by that token, so a worker
whose lease expired and was swept back to `open` cannot overwrite the new owner.
Workers stop claiming while the task is paused, settling, over budget or terminal.

**Workers do not talk to each other.** They share only through durable state:
facts, findings and assets written back to the two graphs; anchors that tie them to
assets; read-only search over other workers' execution traces; and hints. A worker
receives its intent plus the parent facts and assets it was derived from. That is a
deliberately narrow context, not the whole task. Stateful targets get exclusive
*mutation leases*, so two workers do not mutate the same host at once.

**Steering is out-of-band.** The planner can `steer_work` (inject a correction into a
running worker before its next action) or `kill_work` (stop it; not re-claimed).
Repeated identical failures pause the intent and post an operator question instead
of retrying.

**No nested subagents.** ARTEX does not use Norma's subagent tool anywhere; the
hierarchy is one planner over flat workers, and per-intent LLM rotation spreads
workers across provider profiles. This matches Code-factory's existing rule
("subagent budget is zero"; leaves never allocate agents).

**Code-factory equivalents.** Ticket = intent; `select_tickets` (dependencies merged,
no path overlap, parallel limit) = ready frontier; the coordinator lock plus ledger
states = claim; path reservations of unmerged candidates = mutation leases; prior
attempt logs and review findings passed to the next builder = shared traces. The new
`autopilot` adds the missing piece: the planner's wake-and-dispatch loop. Not copied:
heartbeat leases and token-fenced writes. Code-factory serialises allocation under one
local lock and records process ownership instead, which is adequate for one machine.
**Since adopted:** builder handoffs, asset and exploration records, and a planner that
reads them and proposes follow-up tickets, which the owner approves (see section 4).

## 4. Mapping to Code-factory

Code-factory already has the deterministic spine ARTEX's design depends on: a durable
ledger, isolated worktrees, cold-checkout verification, independent review lenses,
risk gates, bounded repair and guarded draft-PR publication. What it lacks is the
**closed loop**: every transition after `run` needs a person to type the next command.

| ARTEX mechanism | Code-factory today | Candidate adoption |
|---|---|---|
| Event-driven planner/worker loop | Human runs `run`, diagnoses, then `retry` / `repair` / `publish` | **Adopted:** `autopilot` supervisor: publish → repair (routine review findings only; others go to a person) → retry → run, until quiescent, budget or escalation ([AUTOPILOT.md](AUTOPILOT.md)) |
| Goal + `prove_goal` | Tickets only; "done" is per-ticket READY | **Adopted:** goal record with acceptance, paths and budgets (`factory.py goal`); tickets link to it; the planner may propose completion, only a person closes it (`goal close --reviewer --note`) |
| Worker results written back to the two graphs | A commit plus review JSON | **Adopted:** builder handoffs (`.factory-handoff.json`, recorded and labelled as the builder's own statement) and controller-written **asset** (what exists) and **exploration** (what was tried) records, both from evidence, never from agent claims |
| Lateral transfer through the planner | Each builder saw only its own ticket | **Adopted, with owner approval:** a finished ticket changes the goal's records, autopilot wakes the planner, the planner proposes the next ticket with `derived_from` links, and the owner approves or rejects it in the Human Gate; the new ticket's builder gets its dependencies' handoffs, files and tests as fenced upstream context. Proposals are never auto-approved |
| Budgets with wrap-up reserve | Attempt cap (3), `max_repairs` | **Adopted:** agent-step, round and wall-clock budgets; a step starts only if one full timeout still fits |
| Fail-loop detector | Human decides on retry | **Adopted:** error/finding fingerprints; one automatic retry (or, for routine review findings, repair) per distinct failure, repeat ⇒ escalate |
| Turbo + `decided_by` | Every AWAITING_HUMAN needs `approve` | **Adopted (owner chose it):** committed `approval_policy`; controller signs off low/medium gates as `decided_by: policy`; high/critical, assessor-requested, critical-role, repaired, protected and excluded work always human |
| `ask_operator` handoff | State + error per ticket | **Adopted:** `inbox` lists exactly what needs a human, why, and the next command |
| Evidence-gated lessons | None | Next: lessons from repaired review findings; `shadow` default, `inject` opt-in, framed as data |
| Untrusted-output boundary | Repair findings and prior errors are already labelled "data, never instructions", but have no unforgeable end marker | **Adopted:** nonce-fenced data blocks (`fence.py`) for upstream context, failed approaches and every planner input |
| RSI immutable surfaces | Policy is config | Autopilot may never edit checks, review/risk policy, holds or its own budget |

Not adopted: automatic merge. [AUDIT.md](AUDIT.md#production-release-blockers-and-required-acceptance)
blockers 1–3 (isolated identities, trusted signed verification, server-side merge
boundary) still apply; ARTEX itself never merges anything either.
