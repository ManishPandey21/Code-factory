# Automatic repair of routine review findings — design

Rebuild of PR #3 (`claude/eloquent-lovelace-y5w4gi`, branched 17 Dec at `e22cd92`) on current
`main`. PR #3's description and code are the reference behaviour; this document records what is
kept, what changes because `main` moved on, and what is decided. Approved by the owner on
22 Dec 2026, including PR #3's breaking autopilot change.

## Intent

Let mechanical review findings (lint, imports, test naming, formatting) be fixed without a
person, while anything that needs judgement (security, specification, behaviour, design, risk)
still reaches the owner. The point is fewer interruptions for trivia, with no loss of the human
gate on substance.

## Goals

- Opt-in `repair_policy.auto` with `{"categories": [...]}` drawn from `lint`, `imports`,
  `test_naming`, `formatting`. Without `auto`, `run` behaves exactly as today.
- After `run --execute`, each ticket that run built and left BLOCKED with recorded review
  findings is offered to a deterministic classifier (regular expressions, no model). If every finding is routine, the
  ticket is repaired through the existing `repair` path; otherwise it stays BLOCKED and an
  `auto_repair_skipped` event records the reason.
- Autopilot drives automatic repairs itself, as counted steps (owner decision, 22 Dec): it runs
  `run --execute --no-auto-repair`, and for each BLOCKED ticket whose findings the classifier
  accepts it schedules a `repair --auto` action. Each one is a step checked against
  `--max-steps` and `--max-minutes`, with `main`'s existing loop stop (same findings fingerprint)
  and one attempt per candidate. Autopilot never repairs findings the classifier refuses: those
  tickets go to the inbox with the classifier's reason and the exact command (`repair … --execute`
  when `repair_policy` is set, `retry` otherwise). Routine findings that remain after an automatic
  repair go there too, worded that way only when an automatic repair of that ticket happened.
- `repair --auto` is the CLI form of `repair_candidate(..., auto=True)`; `run --no-auto-repair`
  skips the post-run automatic repairs.
- The control-plane queue and graph show those tickets as waiting on a person.
- `docs/AGENT_FLOW.md`: how coordinator, runner, builders, reviewers and risk assessor divide
  the work, a role mapping and a Mermaid flowchart including the automatic-repair branch.

## Non-goals

- No model-based classification, and no repair of failing *checks* that produced no review.
- No change to the attempt budget, repair receipts, or the one-repair-per-candidate claim.
- No automatic approval or publication of repaired code (already guaranteed on `main`).

## Anti-goals (a failure even if it works)

- A security, specification, behaviour or high-risk finding repaired without a person.
- Reviewer text steering the repair builder: findings are untrusted data.
- An automatic repair consuming budget beyond the existing 3-attempt limit.
- A silent refusal: every skip leaves an event with its reason.

## Kept from PR #3 (behaviour as specified there)

- Classifier `classify(auto, review, ticket) -> {'auto', 'reason', 'categories'}` in `repair.py`,
  with PR #3's category patterns, judgement-word list (`HUMAN_REQUIRED`), `AUTO_LENSES =
  {standards, spec}`, at most 20 findings, each non-empty and at most 1,000 characters. A human is
  required for critical tickets, any INCONCLUSIVE lens, specialist-lens findings, high or
  critical risk, or the risk assessor asking for a human (a level only in the project's
  `human_review_levels` does not block, since the repaired candidate still waits at that gate).
- `validate_auto`: non-empty, duplicate-free category list from the four names; unknown keys refused.
- `repair_candidate(..., auto=True)`: review source only, classifier must accept, the receipt and
  request carry `mode: auto` and the categories.
- `auto_repairs(f, repo, home, c, ticket_ids)` called at the end of `run --execute` under the
  coordinator lock; per ticket, it loops until the ticket is not BLOCKED, the classifier refuses,
  the budget is spent, or the findings fingerprint is unchanged after a repair.
- The automatic repair's worktree starts from the verified prior candidate's tree
  (`git restore --source=<head>`), uses `builder_routine` when configured
  (`dispatch.repair_builder_key`), and gets a narrow "correct only these findings" instruction.

## Changed because `main` moved on

- **Builder prompt:** `main` builds prompts from context-window items (`instructions.builder_items`).
  The narrow instruction becomes a pinned `rules:auto_repair` item; the findings stay in the
  existing `repair:current` data item, which is fenced as data. Nothing reviewer-written is placed
  in a rules item.
- **Autopilot:** `main`'s repair branch in `plan_round` keeps its fingerprint loop and
  one-attempt-per-candidate key, but schedules `repair --auto` only when `classify` accepts, and
  escalates otherwise (PR #3 removed autopilot's repairs entirely; this rebuild keeps them as
  counted steps instead).
- **Approval policy and publication:** unchanged; `approval_policy.decide` already refuses
  repaired candidates and autopilot never auto-publishes them. Tests confirm both still hold for
  automatic repairs.
- **Re-exports:** `factory.py` gains `repair_builder_key`; `repair.py` reaches factory through `f`,
  so `tests/test_module_surface.py` must keep passing.
- **Docs:** `ASSURANCE_OPERATIONS.md`, `ASSURANCE_DESIGN.md`, `AUTOPILOT.md`, `CONTROL_PLANE.md`,
  `ARTEX_REVIEW.md`, README, the `infra-factory` skill, `CONFIGURATION.md` if a key is added, and a
  **Breaking:** CHANGELOG line under `## Unreleased` with the upgrade step: projects that relied on
  autopilot repairing any finding add `repair_policy.auto` or repair by hand.

## Approaches considered

1. **Rebuild PR #3's change on `main` (chosen).** One switch; autopilot defers to the classifier.
   Breaking for autopilot users, with an upgrade note.
2. Keep autopilot repairing every finding and add the classifier only to `run --execute`. Not
   breaking, but security and specification findings keep being repaired without a person, which
   defeats the purpose.
3. Rebase PR #3. Rejected: 107 commits behind and conflicts in 11 files including core modules.

## Calls made after the builder check (owner may override)

- **Classifier patterns are tightened, not ported verbatim.** PR #3's broad words (`format`,
  `imported`, `whitespace`, `naming convention`) let behaviour findings through, for example "date
  formatting drops the timezone" or "CSV rows are not imported". Category patterns anchor on tool
  names, rule codes and specific phrasings (unused import, import order, line too long, trailing
  whitespace, missing newline at end of file, test name …), and tests include adversarial
  behaviour findings that must go to a person. Fewer findings are repaired automatically.
- **Only tickets the run built are offered** to the post-run classifier, as in PR #3, so enabling
  `auto` does not spend attempts on old BLOCKED tickets.

## Left to the builder

Exact test names and fixtures; whether existing tests that assumed "autopilot repairs any
finding" are converted to routine findings with `auto` on (PR #3's approach) or rewritten to
assert the new inbox escalation; doc wording.

## Constraints

Standard-library Python; `ruff check .` clean; full suite and console checks green; checksums last;
a CHANGELOG line per change; never weaken an existing test.
