# Audit Remediation (20 Dec 2026 audit) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Resolve all 15 findings of the "Code Factory / Repository Audit" (20 Dec 2026, main `d4ed706`) so unattended approval and publication can be reconsidered.

**Architecture:** Fixes stay inside the existing modules; two small helpers are added (`runtime.committed_config`, `factory.reconcile_ancestry`) plus one stdlib script (`scripts/checksums.py`). Every human decision gets bound to the exact candidate it was made on (head, risk digest, committed config), and every recommendation reads current eligibility, not a past result. The console gets a test harness so its decision flows are covered in CI.

**Tech Stack:** Python 3.10+ stdlib, SQLite hash-chained ledger, `unittest` (run with pytest locally); console: Next.js 16 / React 19 / TypeScript 5.9, adding Vitest + Testing Library + jsdom (dev only).

**Spec:** the audit PDF (uploaded 20 Dec 2026) and the validation reports written for it:
`report-a.md` (01, 05, 12, 13), `report-b.md` (02, 03, 04, 07), `report-c.md` (06, 08, 09, 10, 11), `report-d.md` (14, 15). Design docs it argues from: `docs/superpowers/specs/2026-12-18-context-window-management-design.md`, `docs/superpowers/specs/2026-12-18-planner-handoffs-design.md`, `docs/DESIGN.md`, `docs/CONTROL_PLANE.md`.

**Base:** main after PR 12 (project memory) merges. PR 12 already regenerates `SHA256SUMS` and adds a pinned `memory` context kind; tasks below assume both.

## Validation summary

| # | Audit priority | Verdict | Validated priority | How verified |
|---|---|---|---|---|
| 01 | High | Confirmed, wider than reported: an untracked config can also lower `human_review_levels` with no policy at all | High | ran code |
| 05 | High | Confirmed; the typed reason is also never recorded | Medium-high | ran code |
| 12 | High | Confirmed | High | code reading + JS model (no console test runner exists) |
| 13 | Medium | Confirmed; `j` navigation never leaves the first ticket | Medium | code reading + JS model |
| 02 | Medium | Confirmed | Medium | ran code |
| 03 | Medium | Confirmed; with `--publish` a stale READY ticket is turned into a BLOCKED human escalation | Medium | ran code |
| 04 | Medium | Confirmed; also turns an unapproved AWAITING_HUMAN ticket into READY | Low-medium (needs a base rewind; publish gate still holds) | ran code |
| 07 | Medium | Confirmed; proposal approval has no limit check either | Medium-low | ran code |
| 06 | Medium | Confirmed | Medium | ran code |
| 08 | Medium | Confirmed | Medium | ran code |
| 09 | Medium | Confirmed, numbers match exactly (24,000 counted vs 29,433 rendered) | Low-medium | ran code |
| 10 | Medium | Partly confirmed: ticket JSON was never fenced; the spec says it "stays nonce-fenced" | Low-medium | code reading |
| 11 | Low | Confirmed; nothing reads the wrong label | Low | ran code |
| 14 | High | Confirmed: `protected=false`, no rulesets, no console job | High | GitHub API |
| 15 | Medium | Confirmed at `d4ed706` (216 listed, 221 tracked, 20 stale); fixed in content by PR 12, but nothing prevents a repeat | Medium | sha256sum + git ls-files |

## Owner decisions (accepted by the owner on 19 Dec 2026, as written)

- **D1 (finding 01):** every `--execute` operation (`run`, `approve`, `publish`, `repair`, `policy-approve`, `autopilot --execute`) requires `.infra-factory/config.json` committed at the base and equal to the active config. `init`, `status`, `inbox` and previews stay allowed while it is untracked. *Alternative:* only gate automatic approval (narrower; leaves the "no policy, lowered human levels" path open).
- **D2 (finding 03):** add `factory.py refresh --ticket ID` that moves a stale, unmerged READY/AWAITING_HUMAN ticket back to PENDING without spending an attempt, and let autopilot run it. *Alternative:* document "reject and add a superseding ticket".
- **D3 (findings 12, 13):** add Vitest, `@testing-library/react`, `@testing-library/dom` and `jsdom` as console devDependencies. *Alternative:* extract pure helpers and test them with `node --test` (no new dependencies, but no component-level refresh test).
- **D4 (finding 14):** branch protection on `main` is set by the owner in GitHub: require a pull request, require the status checks `test (…)` ×6, `console` and `checksums`, block force-push and deletion, **0 required approvals** (a sole maintainer cannot approve their own PR). Claude prepares the exact settings; it does not change repository settings.
- **D5 (finding 08):** strict commands (argv contains `--strict-routing`) must carry `provider`, `model` and `effort` fields, checked when the config loads. Existing configs without them fail to load with a message naming the command and field.

## Global Constraints

- Python: stdlib only, runs on 3.10 and 3.14, on Ubuntu, macOS and Windows (CI matrix in `.github/workflows/tests.yml`).
- Tests never call a model provider or GitHub; they use `tests/fake_agent.py`, `tests/assurance_agent.py` and disposable repositories.
- Every state change is written with `records.record`/`records.update` inside the same transaction as the ticket row, so `factory.py ledger-verify` stays green.
- A refusal is a `FactoryError` and exits with code 2 and a message that names what to do next.
- Old ledgers stay readable: new event fields are optional on read.
- Prompt data from agents, tickets or the ledger is rendered with `fence.fenced(label, text)`.
- Never skip or disable a test to get green; a test sized against path length or budgets is re-sized, not loosened.
- Commit messages end with the session's attribution lines; no model identifiers in commits, code or docs.
- `SHA256SUMS` is regenerated as the last change of the branch (Task 4's script, `--write`).

## Review Focus

1. **Legacy ledger rows** without the new fields (`previous` on ancestry events, reject `reason`, planner `routing`): reading them must not crash, and the fallback must be the safe state (BLOCKED, refused), not READY. Tests in Tasks 2 and 5.
2. **Config compared across platforms:** a committed config checked out with CRLF or different key order must still match. Compare parsed JSON through `config_hash`, never bytes. Test in Task 1.
3. **The dialog refresh covers reject and escalate too**, not just approve: a repair while a reject dialog is open must clear its confirmation. Test in Task 3.
4. **The fence overhead with zero unpinned items and with the pinned memory item:** pinned fenced items (memory) must not be counted against the history budget. Test in Task 10.
5. **A goal at its limit when a proposal is approved twice** (idempotent replay) must not double-count or refuse the replay. Test in Task 7.

---

## Phase 1 — Decision controls (High: 01, 05, 12, 13, 14, 15)

### Task 1: Committed configuration gate (finding 01)

**Files:**
- Modify: `runtime.py` (add helpers next to `config()` / `config_hash()`)
- Modify: `factory.py` (call sites: `run --execute`, `approve`, `publish`, `repair`, `policy-approve`)
- Modify: `autopilot.py` (`Autopilot.__init__`: enable `policy_approve` only when the committed config matches)
- Modify: `evidence.py` (`verify_candidate` calls the gate)
- Modify: `README.md` (the "autopilot never approves" wording), `docs/AUTOPILOT.md` (policy section), `GETTING_STARTED.md` (commit step is now required before `--execute`)
- Test: `tests/test_approval_policy.py`, `tests/test_factory.py`

**Interfaces:**
- Produces: `runtime.committed_config(repo: Path, ref: str) -> dict | None` (parsed `git show ref:.infra-factory/config.json`, `None` when absent).
- Produces: `runtime.require_committed_config(repo: Path, c: dict, ref: str = 'HEAD') -> None` — raises `FactoryError('Configuration is not committed at <ref>; commit .infra-factory/config.json before --execute')` when absent, and `FactoryError('Configuration differs from the committed one at <ref> …')` when `config_hash(committed) != config_hash(c)`.

- [ ] **Step 1: Write failing tests**
  - `test_approval_policy.py::test_uncommitted_policy_is_refused`: drop the config from HEAD (`git rm --cached`, commit) so status shows it untracked; `autopilot --execute` leaves B `AWAITING_HUMAN`; `policy-approve --ticket B …` exits 2 with `not committed`.
  - `test_approval_policy.py::test_modified_committed_config_is_refused`: config committed, then edited in place; `policy-approve` exits 2 (dirty base or `differs from the committed`) — the existing protection must survive the change.
  - `test_approval_policy.py::test_committed_policy_approves`: the committed-policy happy path still sets B READY with `decided_by policy`.
  - `test_factory.py::test_uncommitted_config_cannot_lower_human_levels`: untracked config with `human_review_levels: ['critical']`; `run --execute` exits 2; ticket stays PENDING.
  - `test_factory.py::test_committed_config_with_crlf_matches`: commit the config with CRLF line endings and reordered keys; `run --execute` proceeds.
- [ ] **Step 2: Run them; expect the uncommitted and CRLF cases to fail** — `python3 -m pytest -q tests/test_approval_policy.py tests/test_factory.py -k "committed or uncommitted"`.
- [ ] **Step 3: Implement the two helpers and call `require_committed_config` at the start of each `--execute` path and inside `verify_candidate`.** Keep `dirty(repo, allow_config=True)` for `init`/`status`/previews only.
- [ ] **Step 4: Audit tests that write the config without committing** (`test_factory.py` config edits, `test_context_window.py` overflow tests, `test_egm.py`, `test_ticket_controls.py`): add `self.commit()` after each write. Run the full suite (parallel per file) — expect all green.
- [ ] **Step 5: Docs and commit** — `git commit -m "Require the committed configuration for every --execute operation"`.

### Task 2: Reject bound to the candidate and its reason (finding 05)

**Files:**
- Modify: `factory.py` (`reject` arguments and handler)
- Modify: `control_plane_api.py` (`commands()` reject argv; `inbox` text)
- Modify: `control-plane/components/gate/action-dialog.tsx` (reject template gets `{reason}`)
- Modify: `docs/CONTROL_PLANE.md`, `docs/RECOVERY.md`
- Test: `tests/test_assurance.py`, `tests/test_control_plane_api.py`

**Interfaces:**
- Produces: CLI `factory.py reject --repo R --ticket T --expect-head SHA|none --reason TEXT` (both flags required).
- Produces: ledger event `REJECTED` with details `{'action': 'reject', 'reason': str, 'head': str | None}`; ticket `error` = `'Rejected: ' + reason`.
- Consumes (Task 3): the console fills `{reason}` from the dialog's note field.

- [ ] **Step 1: Failing tests**
  - `test_stale_reject_refused_after_repair`: BLOCKED head X → capture X → `repair` gives head Y → `reject --expect-head X --reason r` exits 2 `changed since`; state stays READY at Y.
  - `test_reject_records_reason`: last event details `reason == 'r'`, `head == X`.
  - `test_reject_pending_without_head`: PENDING ticket, `--expect-head none` succeeds.
  - `test_reject_requires_both_flags`: missing either flag exits 2 (argparse).
  - `test_control_plane_api.py::test_reject_command_carries_head_and_reason`: argv contains `--expect-head <head or none>` and `--reason {reason}`.
- [ ] **Step 2: Run; expect failures.**
- [ ] **Step 3: Implement**: compare `row['head_sha']` (or NULL for `none`) under `lock(home)` before `update`; record the event; template placeholder `{reason}` rendered shell-quoted like the existing `{note}`.
- [ ] **Step 4: Run the touched test files; expect PASS.**
- [ ] **Step 5: Commit** — `"Bind reject to the reviewed head and record the reason"`.

### Task 3: Console decisions bound to what was reviewed (findings 12, 13) + console test harness

**Files:**
- Modify: `control-plane/package.json` (devDependencies `vitest`, `@testing-library/react`, `@testing-library/dom`, `jsdom`; script `"test": "vitest run"`), `control-plane/package-lock.json`
- Create: `control-plane/vitest.config.ts` (environment `jsdom`)
- Modify: `control-plane/components/gate/action-dialog.tsx` (snapshot on open)
- Modify: `control-plane/components/gate/gate-queue.tsx`, `control-plane/components/gate/human-gate.tsx` (select by key)
- Modify: `control-plane/lib/types.ts` (`GateItem.key: string`)
- Modify: `control_plane_api.py` (`queue()` adds `key`)
- Create: `control-plane/components/gate/action-dialog.test.tsx`, `control-plane/components/gate/human-gate.test.tsx`
- Test: `tests/test_control_plane_api.py`
- Modify: `docs/CONTROL_PLANE.md`

**Interfaces:**
- Produces: queue items carry `key = f"{ticket}:{need}"`, unique within one response.
- Produces: `dialogSnapshot` held in state when the dialog opens: `{ head: string | null, riskDigest: string | null, holdVersion: number | null, command: string }`; a mismatch with live `detail` sets `stale = true`.

- [ ] **Step 1: Failing tests**
  - Python `test_queue_keys_unique_for_breaker_and_risk_review`: a ticket with an open breaker and a risk review yields two items with distinct `key`s.
  - `action-dialog.test.tsx` — `resets confirmation when head or digest changes on refresh` (approve: render with head A, tick confirm, type note, rerender with head B → no command `<pre>`, banner text `Candidate changed`), and the same for reject (head change) and escalate (hold version change).
  - `human-gate.test.tsx` — `two rows for one ticket select independently`: items T1/breaker, T1/risk, T2/risk; click row 2 → only row 2 has `aria-selected=true` and the detail shows the risk review; pressing `j` twice from row 1 reaches T2.
- [ ] **Step 2: `npm ci && npm test` in `control-plane/`; expect failures.**
- [ ] **Step 3: Implement** the snapshot (render the command from it; on mismatch clear `confirmed`, hide the copy block, show `Candidate changed — review again` with a `Review again` button that re-snapshots) and key-based selection (`?ticket=` preselects the first item with that ticket; `GateDetail key={item.key}`).
- [ ] **Step 4: `npm test`, `npm run typecheck`, `npm run build`; Python test file; expect PASS.**
- [ ] **Step 5: Commit** — `"Bind console decisions to the reviewed candidate; select gate rows by decision"`.

### Task 4: CI gates for the console and the checksum manifest (findings 14, 15)

**Files:**
- Create: `scripts/checksums.py` (`--check` / `--write`)
- Modify: `.github/workflows/tests.yml` (jobs `console` and `checksums`)
- Create: `tests/test_checksums.py`
- Create: `docs/REPOSITORY_SETTINGS.md` (the branch-protection settings of decision D4, for the owner to apply)
- Modify: `README.md` / `docs/README.md` (link), `CHANGELOG.md`

**Interfaces:**
- Produces: `python3 scripts/checksums.py --check` exits 0 when `SHA256SUMS` lists exactly `git ls-files` minus `SHA256SUMS`, each with its current sha256; otherwise exits 1 listing `missing:`, `extra:` and `changed:` paths. `--write` regenerates it (sorted, `LC_ALL=C` order, two spaces between digest and path).

- [ ] **Step 1: Failing tests** (`tests/test_checksums.py`, temp git repo): `test_check_passes_on_fresh_manifest`, `test_added_file_is_missing`, `test_changed_file_is_reported`, `test_removed_file_is_extra`, `test_write_then_check`.
- [ ] **Step 2: Run; expect failures (script absent).**
- [ ] **Step 3: Implement the script; add CI jobs:** `checksums` (ubuntu, Python 3.14, `python scripts/checksums.py --check`), `console` (ubuntu, Node 22, `working-directory: control-plane`, `npm ci`, `npm run typecheck`, `npm test`, `npm run build`).
- [ ] **Step 4: Run tests; run `python3 scripts/checksums.py --write && python3 scripts/checksums.py --check`; expect PASS.**
- [ ] **Step 5: Write `docs/REPOSITORY_SETTINGS.md`** with the exact ruleset (decision D4) and the matching `gh api` call for the owner. Commit — `"Check the console and the checksum manifest in CI"`.
- [ ] **Step 6 (owner, after the PR's CI shows the new job names):** apply the ruleset in GitHub settings.

---

## Phase 2 — Ticket and goal lifecycle (02, 03, 04, 07)

### Task 5: One locked ancestry reconciliation (findings 02, 04)

**Files:**
- Modify: `factory.py` (extract the ancestry loop from `run`; new `reconcile` action)
- Modify: `autopilot.py` (`Autopilot.loop`: `reconcile --execute` at the start of every executed round, before `tickets()` and `plan_round`)
- Modify: `docs/AUTOPILOT.md`, `docs/TICKET_SCHEMA.md`, `docs/RECOVERY.md`
- Test: `tests/test_factory.py`, `tests/test_autopilot.py`

**Interfaces:**
- Produces: `factory.reconcile_ancestry(con, repo: Path, base: str, rows: list, execute: bool) -> list[dict]`, each change `{'ticket', 'from', 'to', 'previous'}`.
- Produces: CLI `factory.py reconcile --repo R [--execute]` (under `lock(home)`, same clean-base precondition as `run`), printing `{"changes": [...]}`.
- Produces: event `{'action': 'ancestry', 'base': sha, 'previous': state}` on →MERGED; on lost ancestry the latest such event's `previous` is restored (BLOCKED / AWAITING_HUMAN / READY); with no `previous` (legacy) → BLOCKED, error `Merge ancestry lost; reconcile before retry` (prefix added to `INSPECT_FIRST`).

- [ ] **Step 1: Failing tests**
  - `test_autopilot.py::test_final_merge_with_nothing_waiting_is_recorded`: A READY → ff-merge → `autopilot` preview leaves A READY (read-only) → `autopilot --execute` stops with A MERGED, no inbox item for A, no `publish A` planned.
  - `test_factory.py::test_lost_ancestry_restores_blocked_review`: REJECT ticket → BLOCKED → ff-merge → MERGED → reset base → `run --execute` → BLOCKED, review still `CHANGES_REQUIRED`.
  - `test_factory.py::test_lost_ancestry_keeps_human_gate`: AWAITING_HUMAN → MERGED → reset → AWAITING_HUMAN.
  - `test_factory.py::test_lost_ancestry_legacy_event_blocks`: hand-written legacy ancestry event without `previous` → BLOCKED with the new error.
- [ ] **Step 2: Run; expect failures.**
- [ ] **Step 3: Implement** the helper, have `run` call it, add the `reconcile` action, call it from `Autopilot.loop` (journal it as a non-agent step; non-zero exit stops the round).
- [ ] **Step 4: Run `tests/test_factory.py tests/test_autopilot.py`; expect PASS.**
- [ ] **Step 5: Commit** — `"Reconcile merge ancestry in its own locked step and restore the prior state"`.

### Task 6: Recommendations use current eligibility; `refresh` (finding 03)

**Files:**
- Modify: `factory.py` (`status` adds `verification_error`; new `refresh` action)
- Modify: `autopilot.py` (`plan_round` publish and policy-approve only when `verification_current`; plans `refresh` for stale READY/AWAITING_HUMAN; `inbox` stale need)
- Modify: `control_plane_api.py` (`commands()` adds `refresh`)
- Modify: `docs/RECOVERY.md`, `docs/AUTOPILOT.md`
- Test: `tests/test_autopilot.py`, `tests/test_factory.py`

**Interfaces:**
- Consumes: Task 5's `reconcile` (so a merged ticket is never seen as stale READY).
- Produces: CLI `factory.py refresh --repo R --ticket T` — READY/AWAITING_HUMAN, unmerged, `verification_current` false → PENDING; `attempts` unchanged; event `{'action': 'refresh', 'reason': <verification_error>}`. Refused (exit 2) when evidence is still current.
- Produces: inbox need `rebuild against current base` with the reason, replacing `publish or merge` / `human risk review` when stale.

- [ ] **Step 1: Failing tests**
  - `PlanTests.test_stale_candidate_is_not_published_or_recommended` (unit): READY, `verification_current=False`, `publish=True` → actions `['refresh B']`, inbox need starts with `rebuild`.
  - `test_inbox_after_sibling_merge_asks_for_rebuild` (integration): A, B READY; merge A; `autopilot --execute --publish` → A MERGED; B refreshed and rebuilt, ending READY with `verification_current` true on the new base; B is never BLOCKED; no `publish B` is attempted while its evidence is stale.
  - `test_refresh_refused_when_current` and `test_refresh_keeps_attempts`.
- [ ] **Step 2: Run; expect failures.**
- [ ] **Step 3: Implement.** Keep `publish`'s own `verify_candidate` unchanged.
- [ ] **Step 4: Run the two test files; expect PASS.**
- [ ] **Step 5: Commit** — `"Recommend and publish only current candidates; add refresh for stale ones"`.

### Task 7: One goal ticket limit for every entry point (finding 07)

**Files:**
- Modify: `goals.py` (shared count), `planner.py` (use it; `approve_proposal` passes its reservation), `records.py` (`add_ticket` enforces it), `factory.py` (`add --over-limit --reviewer --note`)
- Modify: `docs/AUTOPILOT.md` (goal budgets)
- Test: `tests/test_proposals.py`, `tests/test_planner.py`

**Interfaces:**
- Produces: `goals.goal_load(con, goal_id: str, exclude_proposal: str | None = None) -> int` = goal tickets in any state + PROPOSED proposals (minus `exclude_proposal`).
- Produces: `records.add_ticket(con, c, t, idempotent=False, reservation: str | None = None, override: dict | None = None)`; refuses with `max_tickets N reached for goal G (tickets plus pending proposals)`; `override = {'reviewer', 'note'}` recorded in the PENDING event details.

- [ ] **Step 1: Failing tests** (`tests/test_proposals.py`): `test_manual_add_refused_when_pending_proposal_holds_last_slot`, `test_approve_consumes_its_own_reservation`, `test_approve_refused_when_goal_full` (proposal stays PROPOSED), `test_over_limit_override_requires_reviewer_and_is_recorded`, `test_idempotent_replay_of_approved_proposal_is_not_refused`.
- [ ] **Step 2: Run; expect failures.**
- [ ] **Step 3: Implement**; the planner's inline count is replaced by `goal_load` (planner tests must stay green unchanged). Issue intake (`issue_intake.py`) goes through `add_ticket` and inherits the check.
- [ ] **Step 4: Run `tests/test_proposals.py tests/test_planner.py tests/test_goals.py tests/test_issue_intake.py`; expect PASS.**
- [ ] **Step 5: Commit** — `"Apply the goal ticket limit to manual intake and proposal approval"`.

---

## Phase 3 — Agent execution (06, 08, 09, 10, 11)

### Task 8: Planner routing evidence (finding 06)

**Files:**
- Modify: `evidence.py` (move `strict_routing` and `routing_evidence` here), `dispatch.py` (re-export both for existing importers), `planner.py` (`run_planner` validates before reading the result), `context_window.py` (import from `evidence`)
- Modify: `docs/MODELS_AND_AGENTS.md` (evidence per agent run names the planner)
- Test: `tests/test_planner.py`

**Interfaces:**
- Produces: `evidence.routing_evidence(result_path: Path, spec: dict) -> dict | None` (same behaviour as today's `dispatch.routing_evidence`); `planner_result` event gains `routing` (file, sha256, provider, model, effort).

- [ ] **Step 1: Failing tests:** `test_strict_planner_without_routing_evidence_fails_the_run` (error mentions `Missing routing evidence`, no proposals, `planner_runs == 1`), `test_strict_planner_with_mismatched_routing_fails`, `test_strict_planner_routing_recorded`.
- [ ] **Step 2: Run; expect failures.**
- [ ] **Step 3: Implement** (a routing failure goes through the planner's existing `_fail` path).
- [ ] **Step 4: Run `tests/test_planner.py tests/test_autopilot_planner.py tests/test_routing_v034.py`; expect PASS.**
- [ ] **Step 5: Commit** — `"Require routing evidence from strict planner runs"`.

### Task 9: Strict command fields checked at load; working compactor example (finding 08)

**Files:**
- Modify: `runtime.py` (`config()` calls the new check), `context_window.py` (`compactor_for` reports a config error, not a breaker-counted failure)
- Modify: `docs/CONTEXT_WINDOW.md` (example gains `provider`, `model`, `effort`; argv uses `"--model", "{model}"`), `CHANGELOG.md` (config change note)
- Test: `tests/test_context_window.py`, `tests/test_routing_v034.py`

**Interfaces:**
- Produces: `runtime.validate_strict_command(name: str, spec: dict) -> None`: for argv containing `--strict-routing`, requires non-empty `provider`, `model`, `effort`; the values after `--provider` and `--effort` equal the fields; `--model` is followed by `{model}` or the same literal. Error names `commands.<name>.<field>`.

- [ ] **Step 1: Failing tests:** `test_documented_compactor_config_accepts_matching_receipt` (parses the JSON block from `docs/CONTEXT_WINDOW.md`, swaps in the fixture bridge, matching receipt → summary returned, no `autocompact_failed`), `test_strict_command_missing_route_fields_rejected_at_config` (names `commands.compactor.provider`).
- [ ] **Step 2: Run; expect failures.**
- [ ] **Step 3: Implement**; update any test config fixtures with strict commands that lack the fields (re-sized, not loosened).
- [ ] **Step 4: Run full suite (parallel per file); expect PASS.**
- [ ] **Step 5: Commit** — `"Check strict command routing fields at load; fix the compactor example"`.

### Task 10: History budget counts what is sent (finding 09)

**Files:**
- Modify: `context_window.py` (`unpinned_tokens`, `over`, boundary token fields, `sent_unpinned_tokens`, `context_budget` event)
- Modify: `docs/CONTEXT_WINDOW.md` (budget definition)
- Test: `tests/test_context_window.py`

**Interfaces:**
- Produces: `context_window.item_cost(item: Item) -> int` = `tokens(fenced(item.label, item.text, nonce='0' * 16)) + 1` for unpinned items (and the rendered summary); `unpinned_tokens` sums it; `context_budget` gains `rendered_unpinned_tokens` measured from the final render.

- [ ] **Step 1: Failing tests:** `test_budget_counts_fence_overhead` (100 upstream items × 720 ASCII bytes, budget 24,000 → at least one boundary and `rendered_unpinned_tokens <= 24000`), `test_reactive_retry_budget_uses_rendered_cost`, `test_pinned_memory_fence_is_not_counted` (Review Focus 4).
- [ ] **Step 2: Run; expect failures.**
- [ ] **Step 3: Implement**; if the final render is still over budget, run one more snip pass.
- [ ] **Step 4: Run `tests/test_context_window.py tests/test_project_memory.py tests/test_upstream_context.py`; re-size fixtures that were sized just under the old count; expect PASS.**
- [ ] **Step 5: Commit** — `"Count fence formatting in the history budget"`.

### Task 11: Ticket JSON fenced as data (finding 10)

**Files:**
- Modify: `instructions.py` (`ticket:json` item gets `meta={'data': True}`; one rules sentence `The ticket is in the TICKET data block below.`), `context_window.py` (`render` fences items with `meta['data']`)
- Test: `tests/test_context_window.py`

**Interfaces:**
- Produces: rendered builder prompt contains `<<DATA TICKET n>>` … ticket JSON … `<<END TICKET n>>`; `ticket:handoff` and `ticket:egm` stay unfenced (controller instructions). Item `text` and `sha256` are unchanged.

- [ ] **Step 1: Failing tests:** extend `test_builder_items_order_and_conventions` (ticket JSON lies between the DATA/END lines with one nonce; handoff rules outside; `prompt.index('{')` assertion kept); `test_ticket_text_cannot_close_its_fence` (description containing `<<END TICKET x>>`).
- [ ] **Step 2: Run; expect failures.**
- [ ] **Step 3: Implement.** Reviewer and risk prompts: same treatment, in this task, with the same test shape in `tests/test_assurance.py`.
- [ ] **Step 4: Run `tests/test_context_window.py tests/test_assurance.py tests/test_upstream_context.py tests/test_factory.py`; expect PASS** (fixtures find the ticket by its first `{`, which still works).
- [ ] **Step 5: Commit** — `"Fence ticket JSON as data in agent prompts"`.

### Task 12: Overflow outcome only when confirmed (finding 11)

**Files:**
- Modify: `agent_bridge.py` (`write_overflow` marks the run; `main` labels the outcome from that mark; keep the CLI's own code)
- Modify: `docs/MODELS_AND_AGENTS.md` (outcome values)
- Test: `tests/test_bridge.py`

**Interfaces:**
- Produces: evidence `outcome` is `prompt_too_long` only when an overflow marker was written; `cli_exit_code` records the CLI's own code; a CLI exit 3 without a match makes the bridge exit 1.

- [ ] **Step 1: Failing test:** `test_cli_exit_3_without_overflow_is_cli_failed` (fake `claude` exits 3 with unrelated stderr → `outcome == 'cli_failed'`, `cli_exit_code == 3`, no `.overflow.json`, bridge exit 1). Keep `test_claude_overflow_writes_marker` asserting `prompt_too_long`.
- [ ] **Step 2: Run; expect failure.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `tests/test_bridge.py tests/test_context_window.py`; expect PASS.**
- [ ] **Step 5: Commit** — `"Label prompt_too_long only for a confirmed overflow"`.

---

### Task 13: Audit record, validation and release notes

**Files:**
- Create: `docs/AUDIT_2026_12_20.md` (each finding: verdict, fix commit, test names; the owner-applied settings of D4)
- Modify: `docs/AUDIT.md` (release-decision section points to it), `docs/VALIDATION_CURRENT.md` (suite counts per platform from CI), `CHANGELOG.md`, `docs/README.md`
- Modify: `SHA256SUMS` (via `scripts/checksums.py --write`, last)

- [ ] **Step 1:** Write the audit record from the commit log; each of the 15 findings names its fix commit and test(s).
- [ ] **Step 2:** Full suite (parallel per file), `npm test`/`typecheck`/`build` in `control-plane/`, `scripts/checksums.py --check`; record the counts.
- [ ] **Step 3:** Commit — `"Record the 20 Dec audit remediation"`.

## Order and dependencies

- Phase 1 first (it is what the audit asks to fix before unattended use). Task 4 depends on Task 3 for the `npm test` script.
- Task 6 depends on Task 5. Tasks 7–12 are independent of each other.
- Tasks 9, 10 and 11 all touch `context_window.py`; run them in that order.
- One PR per phase keeps each reviewable (≈4–5 tasks each); the ruleset (D4) is applied after the Phase 1 PR adds the `console` and `checksums` jobs.
