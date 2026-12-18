# Goals, planner proposals and evidence-bound handoffs (ARTEX dual-graph model)

Status: draft for owner approval · 2026-12-18

## 1. Intent

The owner wants Code Factory to share work between agents the way ARTEX does:

- **Downward:** a planner turns a broad goal into small intents; capable workers take them, each with
  only the slice of context it needs.
- **Upward:** workers return results into shared, persistent records of *what exists* and *what was
  tried*, each tied to evidence. The planner is not handed a chat reply.
- **Lateral:** workers never talk to each other. When one worker's result creates new work, the
  planner sees the change and proposes the next intent.

The why: give Code Factory a goal, let it work out and build the tickets, and keep the owner's
attention for the decisions that matter. **Owner decision: the planner proposes, the owner approves.**
No planner-proposed ticket enters the queue without a person accepting it.

The source the owner supplied credits ARTEX to "Autumn-27" and cites press articles that could not be
checked. This design follows the BaaRai/ARTEX code audited earlier (docs/ARTEX_REVIEW.md), whose
mechanics match that description.

## 2. What Code Factory already has (do not rebuild)

| ARTEX | Code Factory today |
|---|---|
| Intent | Ticket (`records.validate_ticket`) |
| Ready queue + capability claim | `select_tickets` (dependencies merged, no path overlap, parallel limit) and `dispatch.builder_key` (route by role and complexity) |
| Claim / lease | Coordinator lock + ledger state + path reservations |
| Evidence binding (recording proxy) | Hashed check reports, negative controls, cold-checkout review, retained logs, hash-chained ledger (`event_chain`) |
| Event-driven engine | `autopilot` re-plans each round from ledger state |
| No peer messaging, no nested agents | Subagent budget 0; agents share only through ledger and Git |
| Fail-loop detector | Autopilot fingerprints; one automatic retry/repair per distinct failure |

A recording proxy is **not** adopted: the factory's equivalent is its hashed test and review evidence.

## 3. Gaps this design closes

1. **No goal and no planner.** A person writes every ticket.
2. **No upstream context.** A builder sees its own ticket and its own earlier failures
   (`instructions.builder_prompt`). It does not see what its `depends_on` tickets produced.
3. **No shared record.** Results are a commit plus review JSON. Nothing records what exists or what was
   tried in a form a later agent or the planner reads.
4. **No follow-up work.** When a ticket finishes, nothing proposes the next one.

## 4. Goals, non-goals, anti-goals

**Goals**
- A goal record with objective, acceptance criteria, allowed paths and budgets.
- A planner agent that proposes tickets for a goal and wakes on ledger changes.
- Every proposal waits in the Human Gate; an approved proposal becomes a normal PENDING ticket.
- Two ledger records filled by the controller from evidence: **assets** (what exists) and
  **exploration** (what was tried).
- A builder handoff (summary, interfaces, caveats) and a context slice for downstream builders.
- The console shows goals, proposals and the new records.

**Non-goals**
- Auto-running proposals. It may become an opt-in rule of `approval_policy` later; it is not built here.
- Automatic merge (AUDIT.md blockers 1–3 still apply).
- Worker-to-worker messaging, steering or killing running workers.
- Cross-machine claims, heartbeat leases or token-fenced writes.
- A recording proxy, vector search or embeddings.

**Anti-goals** (a failure even if it works)
- The planner can widen scope: propose paths outside its goal, or edit checks, policies, holds,
  budgets, skills or protected paths.
- An agent's own claims are recorded as fact. Assets and exploration come only from diffs, check
  reports, review JSON and ledger events. The builder's handoff is labelled as the builder's
  statement.
- Context grows without bound and drowns the builder. Every slice has a hard size cap.
- A planner loop burns budget: it re-plans on no change, or proposes the same failed idea again.

## 5. Constraints

- Python standard library only; SQLite ledger; additive schema migration (`CREATE TABLE IF NOT
  EXISTS`, `ALTER TABLE ADD COLUMN`), as `records.initialize_db` does today.
- Every state change writes a ledger event in the same transaction, so `event_chain` covers goals,
  proposals and decisions. `ledger-verify` must stay green.
- The planner skill and planner prompt template are pinned in `toolchain_identity`, like the role
  skills.
- Agents run through `agent_bridge.py` with the existing grant rules. The planner gets read-only
  repository access and no shell.
- CI runs on Ubuntu, macOS and Windows with Python 3.10 and 3.14.
- Text from agents or tickets placed in another agent's prompt is fenced as data with an unforgeable
  marker (a per-prompt random nonce in the opening and closing lines). The prompt says text inside is
  data, never instructions.

## 6. Approaches considered

**Who decides whether proposed work gets built** (owner chose A)
- **A. Planner proposes, owner approves each ticket in the Human Gate.** Safest. Costs one decision
  per ticket. *Chosen.*
- B. `approval_policy` admits low-risk proposals inside goal scope and budget automatically. Faster,
  but the factory widens its own work. Deferred as an opt-in.

**Where the shared records live**
- **A. New ledger tables, written by the controller from evidence.** One source of truth, covered by
  the hash chain, queryable by the console. *Chosen.*
- B. JSON files committed to the repository. Visible in Git, but they pollute candidate diffs,
  collide with path scope, and agents could edit them.
- C. Derive everything on demand from events and logs. No new storage, but slow, and the planner
  prompt would need ad-hoc reconstruction each time.

**How the builder hands off**
- **A. Builder writes `.factory-handoff.json` at the worktree root; the controller reads it, deletes
  it before the commit, and records it.** Small change, works with every agent CLI. *Chosen.*
- B. Parse the builder's final chat message. Fragile across CLIs.
- C. No builder handoff; context only from the diff. Loses interfaces and caveats the diff does not
  state.

## 7. Design

Delivered in three phases. Each phase ships on its own and is useful alone.

**Ledger subjects (all phases; builder-check call).** Goal and proposal events reuse `events.ticket_id`
with a prefix: `goal:<id>` and `proposal:<id>`. Ticket ids cannot contain `:` (`validate_ticket`),
so these never collide with a ticket, and the hash chain's columns do not change, so old ledgers
still verify. Every view that treats `ticket_id` as a ticket (throughput and transition series,
`ticket_detail`, audit filters, the console) ignores prefixed subjects unless it asks for them.

### Phase 1 — Builder handoff and upstream context

**Handoff.** The builder prompt asks the builder to write `.factory-handoff.json` at the worktree root:

```json
{"schema": 1, "summary": "...", "interfaces": ["receipt_lines(items) -> list[str]"],
 "caveats": ["format_money rounds half-even"]}
```

- Optional: a missing file is not an error. Size cap 8 KB; strings only; at most 20 interfaces and
  20 caveats, each at most 300 characters. An invalid file is recorded as `handoff_invalid` and
  ignored, never fatal.
- The controller reads it before the commit, deletes it, and excludes exactly this name from the
  scope check. `.factory-handoff.json` is added to the protected paths, so no ticket may declare it.
- Stored on the ticket row (new column `handoff_json`) and in the RUNNING→REVIEWING event.
- Reviewers do not see it (they judge the diff cold). The risk assessor does not see it.

**Upstream context.** For each ticket in `depends_on`, the builder prompt gains one fenced block with:
the dependency's id and title, its handoff (labelled "the upstream builder's own statement"), the
files it changed (from `git diff --name-only base head`), the tests it added (from its check report),
and review `notes`. Total cap 12 KB across all dependencies; truncation is marked. Dependencies are
MERGED by the time a ticket runs, so the files are also in the builder's base checkout.

The upstream context and the handoff are **not** pinned in `toolchain_identity` (they are run data),
but the full builder prompt is already retained in logs, so they are auditable.

### Phase 2 — Goals, asset and exploration records

**Goal record (moved here from Phase 3; builder-check call).** The `goals` table, the ticket `goal`
field and `factory.py goal add|list|show|close|abandon|reopen` ship in Phase 2, because the records
below are scoped by goal. Their definition is under Phase 3 "Goal record".

Two tables, written only by the controller, each insert recorded as a ledger event in the same
transaction.

**`assets`** — what exists, per ticket that reached READY:
`id, goal_id (nullable), ticket_id, head_sha, kind, name, path, evidence_sha256, at`.
- `kind = file` for each changed path (added/modified/deleted, from the candidate diff).
- `kind = test` for each test id present in the candidate report and absent from the base inventory
  (the same comparison the negative control already makes).
- `kind = symbol` for top-level `def`/`class` names in changed `.py` files, found with `ast` on the
  candidate content. Other languages: files and tests only.
- `kind = interface` from the handoff, marked `source = builder` (claims, not facts).
- `evidence_sha256` is the hash of the check report or diff the row came from.
- **`status` (builder-check call): `candidate | merged | withdrawn`.** Rows start as `candidate`.
  They become `merged` when the ticket is recorded MERGED, `withdrawn` when it is REJECTED or
  superseded, and go back to `candidate` if `status` finds a MERGED ticket no longer in the base. The
  planner prompt lists merged assets as existing and candidate assets as "verified but not yet
  merged". It never sees withdrawn rows. Status changes are part of the goal digest.

**`exploration`** — what was tried, one row per attempt outcome:
`id, goal_id, ticket_id, attempt, head_sha, outcome, verdict, fingerprint, summary, evidence_sha256, at`.
- **Outcomes are ledger ticket states only (builder-check call):** `READY`, `AWAITING_HUMAN`,
  `BLOCKED` and `REJECTED`. The row is written in the same transaction as that state change, in
  `dispatch.execute_ticket` and the `reject` and `supersede` paths. `verdict` holds the review
  verdict when a review caused the outcome (e.g. `CHANGES_REQUIRED`). Autopilot escalations are not
  recorded here: they live in autopilot memory, not in the ledger.
- `fingerprint` reuses `autopilot.fingerprint` over the error or review findings, so a repeated
  failure has the same fingerprint everywhere.
- `summary` is the first 300 characters of the error or the joined finding titles.

**Use.** A builder also gets a fenced block "Approaches already tried here that failed" (fingerprint +
summary, at most 10 rows, 4 KB). For a ticket with a goal, it covers that goal's failed rows. For a
ticket without one, it covers failed rows of tickets whose paths overlap this ticket's paths
(builder-check call). The planner reads both tables (Phase 3).

**API.** `GET /api/goal?id=` returns the goal with its assets and exploration;
`/api/ticket` gains `handoff`, `assets` and `exploration`.

### Phase 3 — Planner and proposals

**Goal record.** `factory.py goal add --file goal.json`:

```json
{"id": "PRICE", "objective": "Checkout pricing with discounts and receipts",
 "acceptance": ["..."], "paths": ["pricing", "tests"],
 "max_tickets": 8, "max_planner_runs": 6}
```

(Shipped in Phase 2.) Table `goals (id, goal_json, state, planner_runs, last_digest, created, updated)`;
states `OPEN → COMPLETE_PROPOSED → CLOSED`, or `ABANDONED`. From COMPLETE_PROPOSED the owner can also
`goal reopen --reviewer NAME --note "..."`: the goal returns to OPEN, and the note is shown to the
planner the way rejection notes are. Reopening does not reset `planner_runs` (builder-check call). Paths follow ticket path rules. Tickets gain an
optional `goal` field; a ticket with a goal must keep its paths inside the goal's paths.
`factory.py goal list|show|close|abandon` complete the set. Closing needs `--reviewer` and `--note`.

**Planner agent.** New command key `planner` in config, run via `agent_bridge.py` in a fresh read-only
clone of the current base, with Read/Grep only and no shell. It uses the existing `factory-planner`
skill (extended with a "proposal mode" section). Its prompt contains, all fenced as data: the goal;
every ticket in the goal with its state; the goal's assets; its exploration rows; pending and
rejected proposals with the owner's rejection notes. It writes JSON:

```json
{"goal": "PRICE", "proposals": [{"ticket": {...normal ticket...},
   "rationale": "...", "derived_from": ["asset:12", "exploration:7", "ticket:PRICE-001"]}],
 "complete": false, "complete_rationale": null}
```

**Proposals in one run may depend on each other (builder-check call).** The planner gives each
proposed ticket an id. The controller assigns final ids (`<GOAL>-P<n>` on a collision) and rewrites
every sibling reference to match. `proposal approve` refuses a proposal while a proposal it depends
on is still pending, and names it. Rejecting a proposal marks every proposal that depends on it
INVALID ("dependency rejected"), and the planner is told.

**`supersedes` (builder-check call).** A proposal may supersede only BLOCKED or REJECTED tickets of
its own goal. This is the route for retrying an area that failed, which `add_ticket` otherwise
refuses. The Human Gate shows the superseded ticket and its last error next to the proposal, so
the owner sees exactly what it replaces.

**Controller checks on each proposal** (failures are recorded and shown, never auto-fixed):
- `validate_ticket` passes; `goal` equals the planner's goal; every path is inside the goal's paths;
  no protected path.
- The id is new (the controller assigns `<GOAL>-P<n>` if the planner's id collides).
- Not a duplicate: the fingerprint of (normalised title + sorted paths) matches no open ticket, no
  pending proposal, and no proposal the owner rejected.
- `depends_on` names only tickets in the same goal, already MERGED tickets, or sibling proposals
  from the same run.
- `supersedes` follows the rule above.
- The goal's `max_tickets` (tickets + pending proposals) is not exceeded.

Every proposal is stored in table `proposals (id, goal_id, ticket_json, rationale, derived_from, state
PROPOSED|APPROVED|REJECTED|INVALID, reason, decided_by, note, created, decided)`. INVALID ones keep
the failed check in `reason`. **INVALID rows are shown to the planner on its next run, but they are
not part of the goal digest. A run that produced only invalid proposals therefore does not wake the
planner again (builder-check call).**

**When the planner runs (event trigger, inside `autopilot`).** At the start of each round, for each
OPEN goal, compute a digest of (ticket ids and states, asset ids, exploration ids, proposal ids and
states). Run the planner only when the digest differs from `last_digest`, the goal has no pending
proposals, and `planner_runs < max_planner_runs`. **Every run counts and records the digest it saw:
success, malformed output, timeout or crash alike (builder-check call).** A failed run appears in the
inbox as a planner failure. It is retried only after the goal changes again. At most one planner run per goal per round. This
gives ARTEX's "graph change wakes the planner" with debounce and a budget. `factory.py plan --goal G`
runs it on demand under the same checks.

If the planner answers `complete: true`, the goal moves to COMPLETE_PROPOSED and the Human Gate shows
"Confirm goal complete" with the rationale mapped to the acceptance criteria. Only a person closes a
goal.

**Owner decision.** `factory.py proposal approve --id P --reviewer NAME --note "..."` adds the ticket
exactly as proposed (same validation as `add`) and links it to the goal.
`factory.py proposal reject --id P --reviewer NAME --note "..."` records why; the note is fed back to
the planner. Editing a proposal is done by rejecting it with a note, or by adding a hand-written
ticket. Neither autopilot nor `policy-approve` can approve a proposal.

**Lateral transfer, end to end.** Builder A finishes → controller records A's assets and exploration →
goal digest changes → autopilot wakes the planner → planner proposes B with `depends_on: [A]` and
`derived_from` pointing at A's assets → owner approves → B is a normal ticket; when it runs, its
builder gets A's handoff and assets as upstream context.

**Console.**
- Human Gate: new categories "Plan approval" (priority high) and "Confirm goal complete" (normal).
  The detail view shows the proposed ticket, the rationale, links to the `derived_from` records, and
  the exact approve/reject commands.
- Assembly Line: tickets grouped by goal; pending proposals drawn as dashed cards.
- New `/api/goals`; the Agents view lists the planner role with its runs.

**Inbox.** `inbox` and `/api/queue` list proposals and goal-completion confirmations.

## 8. Limits that hold in every phase

- The planner never edits files, checks, policies, holds, budgets or skills; it only writes its result
  JSON. Its proposals cannot name protected paths.
- Proposals need a person; nothing in the factory can approve them.
- Per goal: `max_tickets` and `max_planner_runs`. Autopilot's existing step, round and time budgets
  also count planner runs.
- All agent and ticket text in prompts is nonce-fenced data.
- Assets and exploration come from evidence; builder handoff content is always labelled as the
  builder's statement.

## 9. Testing

- Unit: handoff parsing (missing, oversized, invalid, valid); scope exclusion of the handoff file;
  asset extraction (files, new tests, Python symbols); exploration fingerprints; every proposal
  check; digest-based wake and budget; nonce fencing survives a forged closing line.
- Integration with `tests/fake_agent.py`: a fake planner proposes two tickets for a goal; the owner
  approves one and rejects one; the approved ticket runs; its builder prompt contains the upstream
  handoff; the planner wakes again and does not re-propose the rejected one.
- Ledger: `ledger-verify` is green after goals, proposals and decisions.
- Pilot: rerun the pricing sample as a goal on `pilot/repo8` with the real Claude CLI.

## 10. Left to the builder

- Exact column types, index choices and module layout (a new `goals.py` and `knowledge.py` are
  suggested).
- Wording of the prompt additions and of the planner skill's proposal-mode section.
- Console component structure and styling, within the existing design system.
- Whether the digest uses ids only or ids plus updated timestamps, as long as it changes on every
  state change and never on a no-op round.
