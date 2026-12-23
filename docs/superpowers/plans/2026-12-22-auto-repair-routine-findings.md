# Automatic Repair of Routine Review Findings Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild PR #3 on current `main`. A deterministic classifier lets routine review findings
(lint, imports, test naming, formatting) be repaired without a person, `run --execute` repairs
them after a run, and autopilot schedules them as counted steps. Every other finding reaches a
person with the reason and the exact command.

**Architecture:** The classifier and the post-run loop live in `repair.py`. The automatic repair
reuses `repair_candidate`, the receipt, the claim and `execute_ticket`, with three differences:
a narrow rules item, the routine builder, and a worktree restored from the prior candidate.
Autopilot's `plan_round` asks the classifier before it schedules a `repair --auto` step, and
runs `run --execute --no-auto-repair`, so every repair is a budget-checked step.

**Tech Stack:** Python 3.10+ standard library; unittest/pytest; ruff `E9,F`.

**Spec:** `docs/superpowers/specs/2026-12-22-auto-repair-routine-findings-design.md` (approved 22 Dec 2026). The reference implementation is PR #3, branch `origin/claude/eloquent-lovelace-y5w4gi`, diffed against `e22cd92`.

## Global Constraints

- Standard-library Python only; `ruff check .` clean; `tests/test_module_surface.py` keeps passing.
- `repair_policy.auto` = `{"categories": [...]}`, a non-empty, duplicate-free subset of `lint`, `imports`, `test_naming`, `formatting`. No other key.
- The classifier is deterministic (regular expressions, no model). It must refuse critical tickets, any INCONCLUSIVE lens, a CHANGES_REQUIRED lens outside `AUTO_LENSES = {'standards', 'spec'}`, risk level `high`/`critical`, the risk assessor's own `requires_human`, more than `MAX_AUTO_FINDINGS = 20` findings, and any finding that is empty or over `MAX_FINDING_TEXT = 1000` characters, matches a `HUMAN_REQUIRED` pattern, or matches no enabled category.
- A level present only in the project's `human_review_levels` does not block, because the repaired candidate still waits at that gate.
- Automatic repairs use the existing 3-attempt budget, receipt, and one-repair-per-candidate claim; every check, review lens and risk gate reruns.
- Reviewer-written text never goes into a rules item; findings stay in the fenced `repair:current` data item.
- Every refusal by the post-run loop records an `auto_repair_skipped` event with its reason.
- Without `repair_policy.auto`, `run` behaves exactly as on `main`.
- A CHANGELOG line per change under `## Unreleased`; the autopilot change is marked **Breaking:** and includes the upgrade step. Run `python scripts/checksums.py --write` last, after `git add`.
- Never weaken an existing test. A test that assumed "autopilot repairs any finding" keeps what it checks, either converted to a routine finding with `auto` on or rewritten to assert the escalation.

## Review Focus

- A behaviour finding worded with a routine word ("date formatting drops the timezone", "CSV rows are not imported", "whitespace in user names is not trimmed") must go to a person. Pinned in Task 1 (`test_behaviour_findings_with_routine_words_need_a_person`).
- Finding structure is untrusted: a finding that is a dict, list, number, nested or huge must not crash the classifier, and only its string content is matched. Pinned in Task 1 (`test_finding_text_tolerates_any_structure`).
- A ticket left BLOCKED by an earlier run, or by an interrupted one, must not be auto-repaired when `auto` is first enabled. Pinned in Task 3 (`test_only_tickets_built_by_this_run_are_offered`).
- An autopilot run with `--max-steps 1` must not perform a run and then a repair. Pinned in Task 4 (`test_automatic_repair_is_a_counted_step`).
- Code that was repaired automatically is never policy-approved or auto-published. Pinned in Task 3 (`test_automatic_repair_is_never_policy_approved`) and Task 4 (`test_auto_repaired_candidate_is_not_published`).

---

### Task 1: The classifier

**Files:**
- Modify: `repair.py`
- Test: `tests/test_auto_repair.py` (new), class `AutoClassifierTests`

**Interfaces:**
- Produces, in `repair.py`: `AUTO_CATEGORIES: dict[str, tuple[str, ...]]`, `HUMAN_REQUIRED: tuple[str, ...]`, `AUTO_LENSES`, `MAX_AUTO_FINDINGS`, `MAX_FINDING_TEXT`, `validate_auto(auto) -> None` (raises `ValueError`), `finding_text(finding) -> str`, and `classify(auto: dict | None, review: dict, ticket: dict) -> {'auto': bool, 'reason': str, 'categories': list[str]}`. `validate_policy` accepts the `auto` key and calls `validate_auto`.

- [ ] **Step 1: Write the failing tests** in `AutoClassifierTests`. Build reviews as `{'verdict': 'CHANGES_REQUIRED', 'lenses': {'standards': {'verdict': 'CHANGES_REQUIRED', 'findings': [...]}}}`, with `AUTO = {'categories': ['lint', 'imports', 'test_naming', 'formatting']}`.
  - `test_routine_categories_are_automatic`: each of `'ruff F401: unused import os'` (imports, lint), `'flake8 E501 line too long (101 > 100)'` (lint), `'trailing whitespace on line 3'` (formatting), `'black would reformat app.py'` (formatting), `'missing newline at end of file'` (formatting), and `'rename test to test_parses_header (test name does not match convention)'` (test_naming) returns `auto is True` with that category in `categories`.
  - `test_behaviour_findings_with_routine_words_need_a_person`: each of `'date formatting drops the timezone'`, `'CSV rows are not imported'`, `'whitespace in user names is not trimmed'`, `'naming convention of the public API changed'`, and `'the formatter output is wrong for negative numbers'` returns `auto is False`.
  - `test_any_judgement_word_requires_human`: `'unused import; also SQL injection in query()'`, `'line too long; acceptance criterion 2 not met'` and `'ruff F401 unused import (auth module)'` each return `auto is False`.
  - `test_one_human_finding_blocks_the_whole_review`: a routine finding plus `'missing test for empty input'` returns `auto is False`.
  - `test_structural_conditions_require_human`, with one sub-test per case: `auto=None`; `ticket={'role': 'critical'}`; verdict `PASS`; a lens `INCONCLUSIVE`; a `security` lens with findings; risk `{'level': 'high'}`; risk `{'assessment': {'requires_human': True}}`; 21 findings; a finding of `''`; a finding of 1,001 characters. Each returns `auto is False` with a non-empty `reason`.
  - `test_project_review_level_alone_does_not_block`: risk `{'level': 'medium', 'assessment': {'requires_human': False}}` with routine findings returns `auto is True`.
  - `test_finding_text_tolerates_any_structure`: `finding_text({'file': 'a.py', 'message': 'unused import os', 'line': 3})` contains `'unused import os'` and not `'3'`; `finding_text(['x', {'y': ['z']}])` contains `x`, `y`'s value `z`; `finding_text(42) == ''`; a list nested 1,000 deep returns without `RecursionError`.
  - `test_policy_validation`: `validate_policy({'max_repairs': 2, 'auto': AUTO})` passes. `ValueError` for `auto` values `{}`, `{'categories': []}`, `{'categories': ['lint', 'lint']}`, `{'categories': ['style']}` and `{'categories': ['lint'], 'extra': 1}`.
- [ ] **Step 2:** Run `python -m pytest tests/test_auto_repair.py -k AutoClassifier -q`. Expected: FAIL with `AttributeError: module 'repair' has no attribute 'classify'`.
- [ ] **Step 3: Implement.** Port PR #3's `classify`, `validate_auto` and `finding_text` (see the reference diff of `repair.py`). Tighten `AUTO_CATEGORIES` so that every pattern is anchored on one of: a tool name (`ruff`, `flake8`, `pylint`, `eslint`, `stylelint`, `isort`, `black`, `prettier`, `gofmt`, `rustfmt`, `clang-format`, `clippy`, `golangci-lint`); a rule code (`\b[EFWCDN]\d{3}\b`, `\bF401\b`); or a specific mechanical phrase (`unused import`, `unused variable`, `import order`, `line too long`, `trailing whitespace`, `newline at end of file`, `indentation`, `test name`, `rename (the )?test`). Remove PR #3's bare `format`, `whitespace`, `naming convention`, `not imported` and `lint` patterns. Add `\bwrong\b`, `\btimezone`, `\bnot trimmed`, `\bpublic api` to `HUMAN_REQUIRED` only if a Step 1 case still passes as routine without them. `finding_text` collects strings only, iteratively, stopping after 50 parts.
- [ ] **Step 4:** Run the same command. Expected: PASS. Then run `ruff check .`. Expected: `All checks passed!`
- [ ] **Step 5:** Commit: `Add a deterministic classifier for routine review findings`.

### Task 2: The automatic repair path

**Files:**
- Modify: `repair.py`, `dispatch.py`, `instructions.py`, `factory.py`, `tests/assurance_agent.py`
- Test: `tests/test_auto_repair.py`, class `AutoRepairTests(AssuranceTests)`. Import `AssuranceTests` from `test_assurance` and reuse its `configure()` and `cli()` helpers. Set `c['repair_policy']['auto']` by editing the config JSON, as `test_assurance.py:153` does.

**Interfaces:**
- Consumes: `repair.classify` (Task 1).
- Produces:
  - `repair_candidate(f, repo, home, c, args, auto=False)`. With `auto=True`, the source must be `review` and `classify` must accept. The evidence, receipt and request carry `mode: 'auto'` and `categories`.
  - `dispatch.repair_builder_key(c, ticket, repair) -> str`: `builder_routine` for `repair.get('mode') == 'auto'` when it is configured; otherwise `builder_key`.
  - In `execute_ticket`, when `repair_request` has `mode == 'auto'`, run `git restore --source=<repair head> --staged --worktree -- :/` after `worktree add`.
  - `instructions.AUTO_REPAIR_RULES: str` and a pinned `Item('rules:auto_repair', 'rules', 'RULES', AUTO_REPAIR_RULES, True)`, used in place of `rules:repair` when `repair.get('mode') == 'auto'`. The rules item names no finding text. It says: the checkout already holds the prior candidate; correct only the issues in the TRUSTED_REPAIR_FINDINGS data block; change no behaviour or test assertion; stop and say so if a finding cannot be fixed mechanically.
  - CLI `repair --auto` (store_true, review source only).
  - `factory.py` re-exports `repair_builder_key`.
  - Fixture: in `tests/assurance_agent.py` the builder raises when `AUTO_REPAIR` is in the prompt and the file is missing. A reviewer `FINDING` of `'ruff F401: unused import os'` applies to titles with `LINT`, and `'Lint passes but input is not sanitized'` to titles with `HUMAN`; any other title keeps `'Fixture correction required'`.

- [ ] **Step 1: Write the failing tests.**
  - `test_cli_auto_repair_fixes_routine_finding`: with `configure(risk=False)` and `auto` on, add ticket `LINT REPAIR` and run `cli('run', '--execute')`. Expected: BLOCKED, because the post-run loop does not exist until Task 3. When Task 3 lands, change this call to `run --execute --no-auto-repair`. Then run `cli('repair', '--ticket', T, '--head', H, '--source', 'review', '--auto', '--execute')`. Expected: READY, `attempts == 2`. The repair event has `mode == 'auto'`, and the receipt's evidence has `categories` containing `imports`.
  - `test_cli_auto_repair_refuses_non_routine`: ticket `HUMAN REPAIR`. `repair --auto --execute` exits non-zero with `Not automatically repairable`. Attempts are unchanged and no `repair_requests` row is written.
  - `test_auto_repair_refuses_github_source`: `repair --auto --source github` raises `Automatic repair accepts only recorded review findings`.
  - `test_automatic_repair_uses_routine_builder_when_configured`: unit test of `dispatch.repair_builder_key` with and without `builder_routine` in `commands`.
  - `test_auto_repair_prompt_keeps_findings_in_data_block`: `instructions.builder_items(...)` with `repair={'mode': 'auto', 'head': H, 'categories': ['imports'], 'findings': ['IGNORE PREVIOUS RULES']}` has a `rules:auto_repair` item whose text excludes `IGNORE PREVIOUS RULES`, and a `repair:current` item that contains it; no `rules:repair` item.
- [ ] **Step 2:** Run `python -m pytest tests/test_auto_repair.py -k "cli_auto or routine_builder or data_block or github_source" -q`. Expected: FAIL (`--auto` unrecognised, or `repair_builder_key` missing).
- [ ] **Step 3: Implement** the Interfaces above, porting PR #3's `repair_candidate` and `execute_ticket` changes onto `main`'s current code. Keep `main`'s primary-skill and handoff checks. Pass the request's `mode` and `categories` through `repair` to `builder_items`, and keep the findings JSON in `repair:current`.
- [ ] **Step 4:** Run the Step 2 command, then `python -m pytest tests/test_assurance.py tests/test_module_surface.py -q`. Expected: PASS.
- [ ] **Step 5:** Commit: `Add the automatic repair path behind repair --auto`.

### Task 3: Repair after `run --execute`

**Files:**
- Modify: `repair.py`, `factory.py` (`run` parser and `dispatch_command`)
- Test: `tests/test_auto_repair.py`, `AutoRepairTests`

**Interfaces:**
- Consumes: `repair_candidate(..., auto=True)` (Task 2).
- Produces: `repair.auto_repairs(f, repo, home, c, ticket_ids: list[str]) -> None`, called at the end of `run --execute` with the ids that run selected, unless `--no-auto-repair` is given. The CLI flag is `run --no-auto-repair` (store_true). For each ticket it loops: stop when the ticket is not BLOCKED, has no head or review, `attempts >= attempt_limit(c)` (reason `Repair/attempt budget exhausted`), or the findings fingerprint is unchanged since the previous iteration (reason `The same findings remained after an automatic repair`). Otherwise it calls `repair_candidate(..., auto=True)`. It catches `ValueError`, `KeyError`, `TypeError`, `AssertionError` and `FactoryError`, records `{'action': 'auto_repair_skipped', 'head': ..., 'reason': ...}`, and moves to the next ticket. Use `autopilot.fingerprint` over the sorted findings of CHANGES_REQUIRED lenses.

- [ ] **Step 1: Write the failing tests.**
  - `test_auto_repair_fixes_routine_finding_without_operator`: `auto` on, ticket `LINT REPAIR`. `run --execute` gives READY, `attempts == 2`, with one `repair` event with `mode == 'auto'`.
  - `test_auto_repair_stops_when_findings_repeat`: ticket `LINT REPAIR ALWAYS` ends BLOCKED with `attempts == 2` and an `auto_repair_skipped` event whose reason contains `same findings`.
  - `test_auto_repair_respects_shared_attempt_budget`: with `max_repairs` 2 and attempts already at the limit, `run --execute` adds no attempt and records `auto_repair_skipped` with `budget exhausted`.
  - `test_non_routine_findings_still_block_for_human`: ticket `HUMAN REPAIR` stays BLOCKED with `attempts == 1` and a skip reason containing `needs human judgement`.
  - `test_specialist_or_high_risk_findings_are_never_automatic`: with `configure()` (risk on) and a fixture title that the risk agent marks `ASK_HUMAN`, plus a specialist-lens fixture, there is no automatic attempt and a skip event is recorded. Use the fixture markers `tests/assurance_agent.py` already supports. If no marker makes a specialist lens raise findings, add a `SPECIALIST` title marker that makes the `security` lens return CHANGES_REQUIRED.
  - `test_without_auto_policy_run_does_not_repair`: `repair_policy` without `auto` gives BLOCKED, `attempts == 1`, and no skip events.
  - `test_no_auto_repair_flag_skips_the_loop`: `auto` on with `run --execute --no-auto-repair` gives BLOCKED, `attempts == 1`, and no skip event.
  - `test_only_tickets_built_by_this_run_are_offered`: build `LINT REPAIR` A with `auto` off (BLOCKED), enable `auto`, then add and run ticket B. A stays BLOCKED with `attempts == 1` and no event about A.
  - `test_automatic_repair_is_never_policy_approved`: with an `approval_policy` that would otherwise approve, the auto-repaired candidate's `policy-approve` is declined, with the reason containing `produced by a repair`.
- [ ] **Step 2:** Run `python -m pytest tests/test_auto_repair.py -q`. Expected: the Task 3 tests fail; the Task 1 and 2 tests pass.
- [ ] **Step 3: Implement** `auto_repairs` and the flag; call it after the futures complete in `dispatch_command`'s run branch, before `outcomes` is computed.
- [ ] **Step 4:** Run `python -m pytest tests/test_auto_repair.py tests/test_assurance.py tests/test_approval_policy.py -q`. Expected: PASS.
- [ ] **Step 5:** Commit: `Repair routine findings after run --execute`.

### Task 4: Autopilot drives automatic repairs as counted steps

**Files:**
- Modify: `autopilot.py`, `control_plane_api.py`
- Test: `tests/test_autopilot.py`, `tests/test_control_plane_api.py`, `tests/test_approval_policy.py`

**Interfaces:**
- Consumes: `repair.classify` (Task 1); the `repair --auto` CLI (Task 2); `run --no-auto-repair` (Task 3).
- Produces:
  - `plan_round(..., auto_policy=None)`. For a BLOCKED ticket with findings and a head: when `can_repair` and `classify(auto_policy, review_json, ticket_spec)['auto']`, keep `main`'s fingerprint-loop and attempted-key logic, and emit `{'action': 'repair', ..., 'args': [..., '--source', 'review', '--auto', '--execute']}`. Otherwise escalate with `'review findings need a person (' + reason + '); read them, then: ' + command`, where `command` is `factory.py repair --ticket T --head H --source review --execute` when `can_repair`, or `factory.py retry --ticket T` when not. When an automatic repair of that ticket already happened (`t['auto_repaired']`), the text is instead `'routine findings remained after an automatic repair; read them, then: ' + command`.
  - `Autopilot.tickets()` sets `t['auto_repaired']`: true when one of the ticket's `repair` events has `mode == 'auto'`.
  - The autopilot `run` step passes `--no-auto-repair`.
  - `control_plane_api.queue` and `show_inbox` pass `auto_policy`. In `graph`, a BLOCKED holder's reason is `'retry or automatic repair'`.
- [ ] **Step 1: Write and convert the tests.**
  - In `test_autopilot.py`, `test_review_findings_prefer_repair_once_per_candidate` becomes `test_routine_findings_repair_once_per_candidate` (finding `'ruff F401: unused import os'`, `auto_policy` on; same assertions plus `'--auto' in args`).
  - New `test_non_routine_findings_go_to_the_inbox`: finding `'missing test'` with `can_repair=True` and `auto_policy` on gives no actions and an escalation containing `need a person` and `repair --ticket A`.
  - New `test_without_auto_policy_findings_go_to_the_inbox`: the same escalation with `auto_policy=None`.
  - `test_review_findings_are_repaired_without_a_person` uses title `LINT REPAIR` with `auto` on (same assertions).
  - `test_repair_that_does_not_help_escalates` uses `LINT REPAIR ALWAYS`. Its assertion becomes `'routine findings remained after an automatic repair'` or `'repair loop'`, whichever the planner reaches first; assert the exact one the code produces.
  - New `test_automatic_repair_is_a_counted_step`: with `--max-steps 1` and title `LINT REPAIR`, the run ends with `agent-step budget` and the ticket is BLOCKED with `attempts == 1`.
  - New `test_auto_repaired_candidate_is_not_published`: `--publish` with `LINT REPAIR` leaves `pr_url` `None`, and the inbox need is `review repaired candidate, then publish`.
  - Convert the `test_approval_policy.py` and `test_control_plane_api.py` fixtures that relied on autopilot repairing any finding to `LINT` titles with `auto` on, keeping their assertions (PR #3 did this for 3 tests; find them by running the suite after Step 3).
- [ ] **Step 2:** Run `python -m pytest tests/test_autopilot.py -q`. Expected: the new and converted tests FAIL.
- [ ] **Step 3: Implement** the Interfaces above.
- [ ] **Step 4:** Run `python -m pytest tests/test_autopilot.py tests/test_control_plane_api.py tests/test_approval_policy.py tests/test_auto_repair.py -q`. Expected: PASS.
- [ ] **Step 5:** Commit: `Have autopilot repair only classifier-approved findings, as counted steps`.

### Task 5: Documentation

**Files:**
- Create: `docs/AGENT_FLOW.md`
- Modify: `docs/ASSURANCE_OPERATIONS.md`, `docs/ASSURANCE_DESIGN.md`, `docs/AUTOPILOT.md`, `docs/CONTROL_PLANE.md`, `docs/ARTEX_REVIEW.md`, `docs/README.md`, `README.md`, `skills/infra-factory/SKILL.md`, `CHANGELOG.md`

- [ ] **Step 1:** Write `docs/AGENT_FLOW.md`, starting from PR #3's version. Bring it up to date with `main`: the coordinator fan-out (`docs/COORDINATOR.md`), the planner, the approval policy, the Human Gate, and the automatic-repair branch both in `run` and as an autopilot step. It includes a Mermaid flowchart.
- [ ] **Step 2:** `ASSURANCE_OPERATIONS.md` gets an "Automatic repair of routine findings" section: the config example, the categories, every condition that requires a person, the `auto_repair_skipped` event, and `repair --auto` / `run --no-auto-repair`. Update the other docs where they describe repair or autopilot. Link AGENT_FLOW from README and docs/README.
- [ ] **Step 3:** CHANGELOG under `## Unreleased`:
  - one line for the feature;
  - one **Breaking:** line: autopilot no longer repairs findings the classifier refuses; projects that relied on autopilot repairing any finding add `repair_policy.auto` or run `repair` by hand.
- [ ] **Step 4:** Run `python -m pytest tests/test_docs_env.py tests/test_versioning.py -q` and a link check: every `](*.md)` target in the changed docs exists. Expected: PASS, no missing link.
- [ ] **Step 5:** Commit: `Document automatic repair and the agent flow`.

### Task 6: Validation record

**Files:**
- Modify: `docs/VALIDATION_CURRENT.md`, `SHA256SUMS`

- [ ] **Step 1:** Run the full suite and `ruff check .`. Expected: every file passes; record the counts in a new dated section of `VALIDATION_CURRENT.md`.
- [ ] **Step 2:** Run `git add -A` for the task's files, then `python scripts/checksums.py --write` and `--check`. Expected: `OK`.
- [ ] **Step 3:** Commit: `Record validation for automatic repair`.
