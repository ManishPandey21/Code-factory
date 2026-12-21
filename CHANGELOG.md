# Unreleased

- The remediation of the 20 Dec 2026 audit (findings 01 to 15) is recorded in [docs/AUDIT_2026_12_20.md](docs/AUDIT_2026_12_20.md).
- **Breaking:** a strict planner must leave a routing receipt (finding 06). A planner whose argv contains `--strict-routing` must now write a routing receipt matching its configured provider/model/effort; a run without one fails, records `planner_failed`, records no proposals and uses one of the goal's planner runs (before, it produced proposals). Planner commands written by `configure.py` run through `agent_bridge.py`, which already writes the receipt; only hand-written strict planner commands are affected. `planner_result` gains an optional `routing` field.
- Count the history budget as sent (finding 09). Each unpinned item is counted with its fence lines, so the same `max_history_tokens` compacts earlier. `compact_boundary` `before_tokens`/`after_tokens` and `context_budget.unpinned_tokens` now include fence lines, so new rows are not comparable with older ones; `context_budget` gains `rendered_unpinned_tokens`. The counted cost is never below the rendered size, so the final render fits whenever the counted history does; a history still over budget after every item is snipped is sent as is and recorded.
- Label `prompt_too_long` only for a confirmed overflow (finding 11). The bridge records that outcome, and exits 3, only when it wrote the `.overflow.json` marker; a CLI that itself exits 3 for another reason is now `cli_failed` and the bridge exits 1, so callers never read it as an overflow. Routing evidence gains an optional `cli_exit_code` (the CLI's own code); `exit_code` stays the bridge's own exit code.
- Fence the ticket JSON as data in builder, reviewer and risk prompts (finding 10): it now sits inside a nonce-fenced `TICKET` block, and a ticket description containing a fake `<<END TICKET ...>>` line cannot close it. The builder rules say "The ticket is in the TICKET data block below."; the handoff and EGM lines stay unfenced. Pinned item text and sha256 are unchanged, and the history budget is unchanged because the ticket is pinned; `context_budget.pinned_tokens` counts the ticket text, not its fence lines.
- **Breaking:** check strict command routing fields when the config loads (finding 08, decision D5). A command whose argv contains `--strict-routing` must carry non-empty `provider`, `model` and `effort` fields, and the values after `--provider` and `--effort` in its argv must equal them (`--model` must be followed by `{model}` or the same literal); otherwise `config()` refuses with a `FactoryError` naming `commands.<name>.<field>`. Before, such a command loaded and then failed at run time on every receipt check; for `commands.compactor` each failure counted toward the context breaker as `autocompact_failed`. Configs written by `configure.py` already have the fields; a hand-written one must add them. **Upgrade:** until the fields are added, `status`, `inbox`, `run` and `autopilot` refuse to load the config with a message naming the command and field (all missing or mismatched fields of a command are listed at once, with `.infra-factory/config.json`); add the fields (or re-run `configure.py --apply`) and commit the config before any `--execute`; the console's pages show no routes until then. The compactor example in `docs/CONTEXT_WINDOW.md` now carries them. `compactor_for` re-checks the compactor spec and raises the config error instead of recording a compactor failure.
- Raise the CI test job timeout from 90 to 120 minutes: passing Windows jobs take 72-77 minutes, and slower runners were cancelled at 90 while still passing tests.
- **Breaking:** apply one goal ticket limit to every entry point (finding 07). `max_tickets` now counts goal tickets in any state (MERGED and REJECTED included) plus PROPOSED proposals for `add`, `intake` and `proposal approve` as well as the planner (shared `goals.goal_load`); before, manual intake and approval could exceed it, so scripts that add goal tickets may now exit 2. The refusal reads `max_tickets N reached for goal G (tickets plus pending proposals); ` followed by what that caller can do: from `add`, "add it with --over-limit --reviewer NAME --note TEXT"; from `proposal approve`, "reject another pending proposal, or add the ticket by hand with `factory.py add --over-limit --reviewer NAME --note TEXT`"; from `intake`, the same manual `add --over-limit`, then `link-issue`. Approval consumes its own slot, and an idempotent replay is never refused. `add --over-limit --reviewer NAME --note TEXT` overrides on purpose and records `override` in the PENDING event; `--reviewer` and `--note` are refused without `--over-limit`, and `--over-limit` is refused (exit 2, "--over-limit applies only to goal tickets") for a ticket without a goal. **Upgrade:** a goal already over its limit accepts no new ticket from `intake` or `proposal approve`; add the next ticket with `add --over-limit --reviewer NAME --note TEXT`, or reject pending proposals to free their slots.
- Recommend and publish only current candidates; add `refresh` for stale ones (finding 03, decision D2). `status` reports `verification_error`, the reason a READY or AWAITING_HUMAN candidate's evidence no longer verifies, and the current `base`. Autopilot publishes and runs `policy-approve` only when `verification_current` is true (before, after a sibling merge moved the base, `--publish` tried the stale candidate and the failure turned it BLOCKED, a human escalation). The new `factory.py refresh --repo R --ticket T` moves a stale, unmerged READY/AWAITING_HUMAN candidate back to PENDING (event `{action: refresh, reason, from, head, base, free}`). Its rebuild spends no attempt, even at the limit, only when the base moved since the candidate was built (`free: true`); otherwise it counts like a retry, and at the attempt limit `refresh` itself refuses ("Maximum attempt budget reached; a replacement inherits this history", then reject and add a superseding ticket), so the ticket stays READY. It also refuses (exit 2) while the ticket has a draft PR (merge it and `reconcile --execute` records the merge, or close it, reject the ticket and add a superseding one), while the evidence is current, for any other state, for a held ticket, and, like `run --execute`, unless the base is clean and the configuration committed. Autopilot runs it with `--execute` only when the candidate's build base differs from the current base, once per ticket and base; any other stale cause (a touched worktree, edited evidence), a failed refresh, or a candidate already refreshed once on this base goes to the inbox as "diagnose", whose command names `refresh` (after fixing the cause) or `reject --expect-head HEAD --reason ...`, never `retry`. `inbox` and the console's queue say "rebuild against current base" with the reason instead of "publish or merge"/"human risk review", and "record merge" for a merged head reconcile has not recorded yet. A candidate refused only because the configuration is not committed (or differs), or because the base checkout is dirty or not at `base_ref`, is not stale: `inbox` says "fix the base checkout or commit/revert the configuration" with the gate's message (console category "Fix base or config"), and nothing is refreshed, published or approved for it. The console offers `refresh` (and no `publish` or `approve`) for a stale candidate that is not held, always shows the next command for Rebuild, Record merge and Fix base or config items, skips the currency check for rows with a draft PR, and runs its `git status` checks with `GIT_OPTIONAL_LOCKS=0` so a poll never takes `index.lock` while you merge in the base checkout.
- Reconcile merge ancestry in its own locked step (findings 02, 04). `factory.py reconcile --repo R [--execute]` prints `{"changes": [...]}` (each `{ticket, from, to, previous}`); without `--execute` it writes nothing, with it it needs the clean base and the committed configuration, like `run --execute`. `run --execute` uses the same code, and `autopilot --execute` runs it at the start of every round, so a merge made with nothing else waiting is recorded (before, autopilot stopped with the merged ticket still READY and, with `--publish`, tried to publish it); a refusal stops the round. The MERGED event now records the state the ticket left (`previous`). When the head leaves the base, the ticket returns to that state, with review, checks and head untouched: a BLOCKED review stays BLOCKED and an unapproved risk gate stays AWAITING_HUMAN (before, both became READY). An older MERGED event without `previous` restores BLOCKED with `Merge ancestry lost; reconcile before retry`, which autopilot escalates instead of retrying.
- Say why a Claude agent run failed. When the CLI exits nonzero, `agent_bridge.py` now writes what it reported (the result text, or the tail of its output) to the run log; before, the output was only parsed, so a signed-out reviewer left an empty `review-*.log`. Reviewers also warn up front when no login reaches their fresh profile: no `.credentials.json`, `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN`. That is the normal case on macOS, which keeps a claude.ai login in the Keychain; run `claude setup-token` and export `CLAUDE_CODE_OAUTH_TOKEN`. The sample-app README says so too.
- Fix agent runs on Windows when Claude Code or Codex is installed through npm: `agent_bridge.py` launched the bare name `claude`/`codex` without a shell, which on Windows finds only `.exe` files, so the `claude.cmd` shim failed with `[WinError 2]` and the builder was BLOCKED before any model ran. It now resolves the CLI with `shutil.which` on the run's own `PATH` first.
- Add a sample app built end to end by the factory: `scripts/sample_app_pilot.py` takes a tip calculator (`examples/sample-app/`) through two dependent tickets, TIP-001 (`split_bill` with tip, half-up cent rounding and validation) and TIP-002 (`python -m tipcalc`), each built, cold-checked, attacked by three deliberate defects, reviewed by both lenses and merged into a throwaway `main` before the next one starts; then it runs the finished app and verifies the ledger. A trusted runner outside the app repository reports the operator's acceptance tests and one case per builder test file, so a builder whose own tests miss a defect is blocked. `--agents scripted` needs no model (covered by `tests/test_sample_app.py`, including the blocked weak-tests case); `--agents claude|codex` uses real builders and reviewers.
- Fail loudly when the memory server is unavailable. Before a builder run with memory tools, `agent_bridge.py` starts `memory_mcp.py` once and refuses the run (exit 2, with the server's own error) unless it lists `RecallMemory` and `RecordMemory`. With strict routing it also reads Claude's stream-json `init` message and fails the run when `factory_memory` is not `connected`. Before, a server that died at start showed up only as `CONNECTION_CLOSED` inside the agent's transcript and the run still exited 0. Routing evidence gains `memory_server: {preflight, cli_status}`.
- Add `scripts/memory_pilot.py`, a one-command live pilot of the project-memory tools: one builder run through `agent_bridge.py` with strict routing and a snapshot holding a random codeword; it checks that the agent recalled the codeword with `RecallMemory`, proposed a memory with `RecordMemory`, that the proposal passes the controller's validation, and (Claude) that the transcript shows both MCP calls. Before the agent runs it starts `memory_mcp.py` itself and lists its tools, printing the server's own error, because a server that dies at start shows up in the CLI only as `CONNECTION_CLOSED`.
- Fix `memory_mcp.py` dying at start under Python 3.9 (macOS's `/usr/bin/python3`): `fence.py` used a `str | None` annotation without `from __future__ import annotations`, so the import raised TypeError and the builder ran with no memory tools while `agent_bridge.py` still exited 0.
- `configure.py` now configures the context compactor. With `--provider claude` it defaults to Sonnet 5.5 (`claude-sonnet-5-5`) at low effort, with strict routing and no tool grants; `--route compactor=claude:claude-opus-5-5:low` selects Opus 5.5 and `--no-compactor` leaves AutoCompact off (layers 1 to 3 still run). Codex configurations get no compactor unless routed.
- Add CI gates and a checksum check. `tests.yml` gains a `console` job (Node 22: `npm ci`, `npm run typecheck`, `npm test`, `npm run build` in `control-plane/`) and a `checksums` job; `scripts/checksums.py --check` fails, listing `missing:`, `extra:` and `changed:` paths, unless `SHA256SUMS` lists exactly `git ls-files` minus itself with current digests, and `--write` regenerates it with the same bytes as the old manual command. `docs/REPOSITORY_SETTINGS.md` gives the branch-protection ruleset for `main` (pull request required, the six `test (...)` jobs plus `console` and `checksums` required, no force-push or deletion, no required approvals) and a `gh api` call for the owner to apply after this CI run shows the job names.
- **Breaking:** `reject` now requires `--expect-head SHA|none` and `--reason`; scripts, coordinator sessions and old console tabs that call `reject --ticket X` exit 2. Pass the candidate's full 40-character head from `status` (upper case is accepted; a short SHA is refused with "pass the full 40-character head"), or `none` for a ticket that has no head. The reject is refused if the candidate changed since you reviewed it, and the reason is recorded in the ledger event and the ticket error.
- **Breaking:** `run`, `approve`, `publish`, `repair`, `policy-approve`, `reconcile --execute`, `refresh` and `autopilot` refuse to execute (exit 2) unless `.infra-factory/config.json` is committed at the base and equal to the active configuration, compared as parsed JSON. `plan`, `intake` and `link-issue` only create or link tickets and stay ungated; every approval path is gated. `publish --execute` refuses before touching the ticket, so a READY candidate stays READY. **Upgrade:** commit `.infra-factory/config.json`; that moves the base, so rebuild every READY or AWAITING_HUMAN candidate built before the commit with `factory.py refresh --ticket ID` (free: the commit moved the base, so no attempt is spent), or let `autopilot --execute` do it.
- Phase 1 of the audit remediation (findings 01, 05, 12, 13 and 15, and the CI side of 14): the committed-configuration gate and the bound `reject` above; the console snapshots each decision when its dialog opens and, if the candidate changes, warns "Candidate changed — review again" and clears the confirmation; Human Gate rows are now one per decision (`ticket:need`), so `j` navigation reaches every ticket. Console tests (Vitest, Testing Library, jsdom) run with `npm test`; the CI gates and checksum script are described above. `inbox` prints ready-to-run reject commands with the ticket's real head (or `none`).
- Fix `memory.lock` handling: memory ingestion now retries when the holder releases the lock between a failed attempt and the check, instead of recording an error (flaky on macOS CI).
- Add project memory (docs/PROJECT_MEMORY.md): markdown memories with frontmatter in the factory home, a generated `MEMORY.md` index, deterministic relevance selection (BM25 plus shared paths) into builder prompts as nonce-fenced data, staleness warnings (age, files changed or gone since the memory was verified, unknown commit), and `RecallMemory` / `RecordMemory` tools served to builders by a stdlib MCP server (`memory_mcp.py`) that reads a per-run snapshot and writes only to a per-run outbox. Agent proposals stay `proposed` until `factory.py memory approve`; every change is a hash-chained ledger event and a file edited outside the factory is left out of prompts until `memory verify`. Reviewers and the risk assessor never get memory. `inbox`, `/api/queue` (`memory` key) and `/api/memory` list what needs a person. Add `fence.py` for nonce-fenced data blocks.
- Add `GETTING_STARTED.md`, one path from install to configure, first ticket and publish, and `examples/quickstart.py`, a credential-free run of the two example tickets to READY with fixture agents (covered by `tests/test_quickstart.py`). The README now leads with that 5-minute run; ticket schema, recovery commands, ledger verification and the coordinator prompt move to `docs/TICKET_SCHEMA.md`, `docs/RECOVERY.md`, `docs/LEDGER.md` and `docs/COORDINATOR.md`, indexed in `docs/README.md`.
- Regenerate `SHA256SUMS` from every tracked file (except itself) at this tree. It had not been updated since 0.4.x and listed 96 files, 25 of them stale; it now lists all 216. Check with `sha256sum -c SHA256SUMS`.
- Fix planner clone cleanup. Removal never changes a symlink's target or anything outside the clone, and an unreadable directory no longer raises TypeError. Clone names carry a tag of the factory home (`planner-<tag>-<goal>-<stamp>`) and a run sweeps only its own home's clones, so repositories sharing `INFRA_FACTORY_WORKTREES` cannot delete each other's live clones; untagged clones are swept only from an unshared root. Cleanup failures are recorded as `planner_cleanup_failed` and never fail the run. The planner run also pins `config_sha256` and fails when the configuration changes during the run, and the toolchain is pinned before the prompt reads the skill.
- Write agent prompt files as exact UTF-8 bytes, so `prompt_sha256` matches `planner-prompt.txt` on Windows too.
- Resolve only ASCII-digit `derived_from` ids within SQLite's integer range; a malformed id from the planner no longer breaks `/api/goal`.
- Show the exact record behind each `derived_from` reference of a proposal in the Human Gate. `/api/goal` resolves `asset:<id>`, `exploration:<id>` and `ticket:<id>` into rows (`derived` on each proposal; unknown kinds and ids read as not found), and each reference expands to that row, as text.
- Fix proposal id assignment: ids the planner chose that are kept are reserved before any `<GOAL>-P<n>` is generated. Before, a renamed proposal could take a later sibling's own id (`G-P1`), and that sibling's dependents then pointed at the wrong proposal. A run that renames anything records one `proposal_ids` goal event with the full mapping.
- Check a proposal's dependencies again when it is approved. `proposal approve` is refused, naming the dependency and its state, when a ticket it depends on was rejected or superseded since the planner proposed it, no longer exists, or is outside the goal and neither MERGED nor an open ticket overlapping the goal paths. Open tickets of the same goal remain valid dependencies.
- Remove the planner's read-only clone when its run ends, on success and on failure, with the private Git home made beside it; read-only files are made writable first. The logs stay. A planner run also sweeps `planner-<goal>-<stamp>` clones left by earlier versions (only directories with their own `.git` directory for a known goal that no ticket records as its worktree).
- Pin each planner run: its `planner_run` event records the sha256 of the exact prompt, of each planner skill file and of the pinned toolchain. A command or skill that changes during the run fails it, recorded as `planner_failed` with no proposals stored, as dispatch refuses a builder run.
- Add goals, planner proposals and builder handoffs (ARTEX dual-graph model; see docs/ARTEX_REVIEW.md). `factory.py goal add|list|show|close|abandon|reopen|replan` records goals with acceptance, paths and budgets; tickets may name a `goal`. Builders may write `.factory-handoff.json` (summary, interfaces, caveats); the controller records it, labels it as the builder's statement, and removes it before the commit. The controller records assets (files, new tests, Python symbols, handoff interfaces) and exploration rows (each attempt's outcome and fingerprint) from evidence. A builder gets its dependencies' handoffs, files and tests, and the approaches already tried that failed, as nonce-fenced data. Autopilot runs the read-only `planner` command for a goal when its records change, within `max_planner_runs`; `factory.py plan --goal G` runs it by hand. Its proposals are checked (scope, duplicates, dependencies, budget) and wait for `factory.py proposal approve|reject --reviewer --note`; nothing in the factory approves a proposal or closes a goal. Goal and proposal events use `goal:<id>` / `proposal:<id>` subjects in the hash-chained ledger.
- Show the planner open tickets outside its goal that touch the goal's paths (`overlapping` in its records). A goal ticket on those paths waits for them, so the planner is told to avoid them or depend on them, and a proposal may now name one in `depends_on`. A pilot planner proposed work that collided with an unmerged ticket it could not see.
- Show goals, proposals and the planner in the console. The Human Gate opens plan approvals, goal confirmations and planner failures from `/api/goal` (it showed "Could not load ticket" for them before), with the proposed ticket, rationale, `derived_from` links, superseded tickets and the exact `proposal`/`goal` commands. The Assembly Line draws one lane per goal with pending proposals as dashed cards (`/api/graph` gains `goal`, `goals` and `proposals`). The Agents view shows the planner with its runs from the ledger (`/api/agents`). A `/gate?ticket=` link now keeps its selection while the queue loads. The console proxy allows `/api/goal` and `/api/goals`.
- Add `autopilot`: a supervised closed loop (ARTEX-style planner/worker) that runs, repairs from review findings, retries each distinct failure once, optionally publishes drafts, and stops at a single human `inbox`. It never approves, merges, releases holds or edits policy; fail-loop fingerprints and step/time/round budgets bound it. See docs/AUTOPILOT.md.
- Add `inbox`: list every ticket that needs a person, with the reason and next command.
- Add an optional committed `approval_policy` and `policy-approve`: the controller signs off low/medium risk gates under the owner's rule, recorded as `decided_by: policy`; high/critical, assessor-requested, critical-role, repaired, protected and excluded work always waits for a person.
- Add read-only control-plane API routes (`/api/agents`, `/api/queue`, `/api/ticket`, `/api/graph`, `/api/floor`, `/api/audit`, `/api/worktrees`, `/api/runs`, `/api/run-log`) to the loopback dashboard server.
- Add `control-plane/`, an optional Next.js operator console that binds to 127.0.0.1 and whose proxy answers only loopback, same-origin requests. Its Human Gate split screen shows the AI's justification beside the diff, checks, risk and logs, and composes exact approve/reject/hold commands; it never writes. Its Factory Floor (home) shows what waits on a person, the controller/autopilot heartbeat, throughput and lead-time medians from ledger state changes, pipeline outcomes per time bucket and open work, with token cost and sandbox load marked not instrumented. Its Ledger & Audit view searches and pages attributed ledger events, verifies the ledger hash chain plus deletion and consistency checks, shows the chain head to save elsewhere, and compares each ticket's worktree with Git. Its Assembly Line draws the ticket DAG with ledger state, the agent holding each ticket, lineage highlighting and a drill-down into ledger entries, builder prompt/output and logs. Its Agents & Sandboxes view rebuilds each builder, risk and review run from retained logs into a per-agent roster and timeline, opens a run's output, prompt and result in a console that tails live runs, and lists recent factory commands from the usage trace. See docs/CONTROL_PLANE.md.
- Hash-chain every ledger event (`event_chain`): each event stores the previous event's hash, written in the same transaction, so an edited, deleted or inserted event is detectable. Existing ledgers are sealed in order on the next write and the older events are marked backfilled. Add `ledger-verify [--expect SEQUENCE:HASH]`, which recomputes the chain and checks a head saved outside the ledger to catch a full rewrite or truncation; it exits 1 on any problem. A ledger with no events or not yet sealed is reported as `empty` or `unsealed`, not as tampered. `publish` records the chain head (`SEQUENCE:HASH`) and the verify command in each new draft PR body, and refuses to publish while the chain is broken.
- Create candidate worktrees outside `.git`. Agent CLIs, Claude Code among them, refuse to edit any path under a `.git` directory, so a builder in `<repo>/.git/infra-factory/worktrees` could not write. When the factory home is inside `.git`, checkouts now go to `<repo>.factory-worktrees` beside the repository; `INFRA_FACTORY_WORKTREES` overrides the location.
- Let a negative control fail tests the candidate added. Every declared test must still fail; an extra failure is accepted only when that test is absent from the base inventory, which the controller produces from a fresh base clone and keeps as hashed evidence (`base_report`) so publication re-checks it without rerunning. Before, a builder whose new tests correctly caught the injected defect was blocked.
- Tell reviewers that PASS requires an empty `findings` array and accept an optional `notes` array of strings for non-blocking remarks. Real reviewers passed with nits in `findings`, which the controller rightly refused, but the prompt never stated the rule.
- Add agent role skills: `factory-orchestrator`, `factory-planner`, `factory-builder-backend`, `factory-builder-frontend`, `factory-reviewer`, `factory-tester` and `factory-devops` in `skills/`, with entry points for Claude Code and Codex. The coordinator uses the orchestrator, planner and DevOps skills. The factory puts the builder (by ticket role; critical gets both), tester and reviewer skills into the prompts of the agents it starts, and pins their files with the other trusted tools.
- Fix builder skill access: the primary skill's text now goes into the builder prompt, and the builder gets read-only access to its skill folders (`agent_bridge.py --read-dir`, Claude `Read(//folder/**)` rules). A real Claude builder could not read a skill outside its worktree before. A retry prompt also carries the tail of the failing check log.
- Fix builder shell commands: `configure.py --builder-command` (default: test runners derived from `checks`) plus read-only git become exact `agent_bridge.py --allow-command` grants (Claude `Bash(prefix:*)` rules). The prompt tells the builder to run one command per call and to write files with Write/Edit. Shells, `-c`/`-e` code flags, pipes, redirection and quotes are never granted, and reviewers get no shell. A real Claude builder could not run its own tests before.
- Fix the console during a live run. The Human Gate and Assembly Line no longer flag a RUNNING or REVIEWING ticket as "diagnose" while a live process holds the coordinator or autopilot lock; the stale-ticket escalation still appears once the lock's owner has exited. The Agents view and Assembly Line now mark as working only the reviewers the review policy selects for the ticket's diff, plus the risk assessor when the policy runs one, instead of every reviewer.
- Record the ARTEX security audit, architecture notes and adoption map in docs/ARTEX_REVIEW.md.
- Record minimal local invocation start/finish events without changing authorization or verification.

- Require named test evidence, acceptance-to-test references, and isolated negative controls.
- Split the coordinator into records, dispatch, evidence, instructions and shared runtime.
- Add read-only GitHub Issue intake/linking with atomic, duplicate-safe local provenance.
- Verify hold/release transaction rollback and heading-matched skill navigation.
- Add the MIT licence and Linux/macOS/Windows CI for Python 3.10 and 3.14.
- Breaking: count-only evidence and policies without negative controls require migration; see docs/NAMED_EVIDENCE.md.

# 0.4.2 — durable ticket controls and skill navigation

## Unreleased — Local pilot audit hardening

- Add builder context-window management: typed prompt items under a token budget, Snip, MicroCompact, Context Collapse and AutoCompact layers, non-destructive `compact_boundary` ledger events, verbatim skill re-injection, a compactor circuit breaker (`context reset-breaker`), and one reactive retry on prompt-too-long. Add `context show [--expand N]`, a `context` field on `/api/ticket`, optional `context` config and `commands.compactor`. See `docs/CONTEXT_WINDOW.md`.
- Auto-protect repository paths referenced by checks/verification argv, including base-only deleted inputs.
- Require Git >= 2.29 before controller or cold-checkout work.
- Use explicit UTF-8 text I/O and check path components below trusted roots, allowing OS temporary-root aliases while rejecting internal links/reparse points.
- Reject malformed GitHub API shapes with controlled errors before repair allocation.
- Accept legacy pinned Claude model IDs, allowlist ledger update columns, and display the configured attempt budget.
- Keep AUDIT.md production blockers explicit; native macOS/Windows pilots and external trust infrastructure remain outstanding.


## 0.5.0 — Candidate assurance and live operations

- Select specialist lenses from actual changed paths and project policy; retain mandatory standards/spec reviews.
- Add independent risk assessment with policy floors and exact-candidate human attestations.
- Repair from pinned raw review evidence or allowlisted GitHub Actions runs, bounded by the existing attempt history.
- Add read-only ledger event cursors and a loopback dashboard with live polling, filters and hold/risk visibility.
- Configure specialist/risk routes for either Claude or Codex through the existing fresh-profile bridge.
- Revalidate raw review/risk/routing artifacts at publication; preserve legacy configurations.


- Add a table of contents matching all eight headings in the shared skill.
- Adapt Machinist's durable private holds with version-checked hold/release,
  transactional audit events and dispatch/retry/publication/supersession guards.
- Reserve inactive held ticket paths until release; retain verification separately.
- Add opt-in `add --idempotent` without resetting state, attempts, holds or events.
- Keep status and hold management usable when execution configuration is broken.
- Record the source comparison, upgrade limits and behavioral tests.

# 0.4.1 — Matt Pocock and Superpowers integration

- Add a selected installed-skill inventory with availability, invocation flags,
  and hashes of skill directories and bundled references.
- Add `configure.py --skills-inventory` for either provider, preserving the
  existing single `--tdd-skill` mode.
- Route conditional debugging, completion, feedback and module-design helpers
  to builders; keep orchestration/user-only skills with the coordinator.
- Validate inventories before execution and include helper files in toolchain
  evidence. Reject stale/missing required skills and ambiguous installations.
- Document task-specific use of Matt and Superpowers alongside EGM, without
  competing design loops or recursive agent allocation.

# 0.4.0 — EGM integration candidate

- Add official EGM workflow instructions and matching Claude/Codex skill entries.
- Add `egm.py` to bind approved designs, five review-stage reports and ticket scope.
- Add opt-in `workflow: egm` enforcement at intake, execution, status and publication.
- Require explicit provider/model configuration; all roles can use either provider.
  **Migration:** previous configure invocations without a complete set of routes
  now require `--provider` and `--model`. Existing generated configs still load.
- Validate strict routing receipts against configured provider/model/effort and
  preserve served-model verification limits in controller evidence.
- Add regression and real-Git handoff tests. No paid model run, GitHub publication,
  merge, deployment or external plugin installation performed in this audit.

# Changelog

## 0.3.4 — model/effort routing and attempt history (11 November 2026)

### Added

- **Strict routing** (`agent_bridge.py --strict-routing --effort LEVEL`): pinned full model ids, explicit
  effort passed as both `--effort` and `CLAUDE_CODE_EFFORT_LEVEL` (the CLI lets the variable override the
  flag), model-remapping variables removed, no model fallback, settings `maxEffortLevel` caps refused
  instead of silently clamped, and the result refused unless the requested model served the run.
  The Claude CLI accepts unknown effort names silently, so effort is validated here.
- **Routing evidence**: `<result>.routing.json` per agent run (requested vs. served model, effort controls,
  tokens, cost, duration, denied tool names, outcome; never credentials) and the builder's full
  transcript. The factory records it in the ledger / review and blocks when a strict command produced none.
- **Risk/complexity routing**: optional ticket field `complexity` (`routine` | `complex`); commands
  `builder_routine`, `builder_complex`, `builder_critical`, and `reviewer_<lens>_critical` escalation for
  `role: critical`. Older configurations keep routing by `role`.
- **Attempt history across replacement tickets**: optional ticket field `supersedes`. A replacement
  inherits the highest attempt count of what it replaces and closes it (REJECTED, history kept); a ticket
  with the same paths as an unfinished ticket that has used attempts is refused unless it declares
  `supersedes`; an exhausted history cannot be renamed into a new budget.
- `configure.py` writes pinned, effort-explicit, strict commands for every role (`--route` overrides).

### Release manifest

The 0.3.3 archive shipped the 0.3.1 `SHA256SUMS`: the four entries that did not match
(`CHANGELOG.md`, `README.md`, `factory.py`, `tests/test_regressions_v031.py`) are exactly the files 0.3.2
and 0.3.3 changed, and every 0.3.1-era file matched. This release regenerates the manifest from the
reviewed 0.3.4 tree. A manifest shipped beside the code still proves nothing against a modified copy:
pin the runtime hashes in the consuming project.

## 0.3.3 — audit fixes (11 November 2026)

### Fixed

- **Reviewers were not shown the source of a rename.** Cold evidence `files` and the saved diff used default rename detection, which omits the deleted path. Both now use `--no-renames`, so a PASS must attest every added, modified and deleted path.
- **A merged blocked candidate never unblocked dependents.** Ancestry promotion only looked at READY. A BLOCKED head that was merged anyway left dependents PENDING forever. Merged BLOCKED heads become MERGED. An unmerged BLOCKED ticket is not rewritten to READY.
- **Parallel worktree creation and commits.** `worktree add` and the controller commit take a shared lock. Two tickets still build and review concurrently; only the shared Git mutations are serialized.
- **Control characters in ticket paths** are rejected so a newline cannot desynchronize the porcelain parser.

### Not changed

Same-account execution is not a sandbox. There is still no automatic merge or production revert. The full-stack minimum matrix is unchanged.

## 0.3.2 — audit fixes (11 November 2026)

Reproduced on the unmodified 0.3.1 tree before the change. Linux only; not exercised on Windows, macOS, real Claude/Codex CLIs, or GitHub.

### Fixed

- **Out-of-scope deletion hidden as a rename.** After the controller commit, scope was checked with `git diff --name-only`. Rename detection lists only the destination, so a commit that deletes a file outside the ticket by renaming it onto an allowed path looked in-scope and could reach READY. Scope now uses `--name-status --no-renames`. The controller commit also runs with an empty `core.hooksPath` and `--no-verify`, so a repository `pre-commit` hook cannot restage extra paths into the candidate.
- **Dependency cycles waited forever.** A ticket whose dependency chain returned to itself stayed PENDING with "dependencies not merged". `add` now rejects the cycle.
- **Intake was invisible in the ledger.** `add` wrote no event row. It now records PENDING.

### Not changed

The trust model is unchanged: same-account execution is not a sandbox, merge and production revert stay manual, and the minimum full-stack test matrix (frontend unit/component/visual/e2e, backend unit/api/integration, shared contract) is unchanged. See `docs/AUDIT.md`.

## 0.3.1 — audit fixes (10 November 2026)

Every item below was reproduced against the unmodified 0.3 package before it was changed, and each has a regression test in `tests/test_regressions_v031.py`. Linux only; nothing here was exercised on Windows or macOS, with real Claude/Codex CLIs, or against GitHub.

### Fixed

- **Overlapping candidates from one base.** A PENDING ticket whose paths overlap a READY-but-unmerged (or in-flight) ticket was dispatched anyway. Unmerged candidates now hold their paths until merged or rejected.
- **Publication destroyed verification on transport noise.** stderr was merged into parsed stdout, so an SSH host-key warning on `git ls-remote` produced a false "origin base differs", and a `gh` update notice broke PR lookup after the branch was already pushed. Both revoked READY. stderr is now kept in `<log>.stderr`.
- **Network/auth/CLI failures revoked READY.** A missing remote, an offline network or an absent `gh` forced a full rebuild and consumed one of three attempts. Transport failures now leave READY intact with an explanatory `error`; rerunning `publish` resumes. Identity, evidence and remote-base mismatches still revoke.
- **Unrecoverable lock.** A controller killed outside a ticket run left `coordinator.lock` with no command able to clear it. New `unlock --repo PATH` removes it only when the owner is a dead process on this host and no ticket is in flight.
- **Terminated controller orphaned its agents.** SIGTERM left builders/reviewers running, the lock held and the ticket RUNNING. SIGINT/SIGTERM now kill owned process groups, release the lock and record BLOCKED. Ctrl-C previously waited for agents to finish.
- **Windows: liveness probe killed the probed process.** `os.kill(pid, 0)` calls `TerminateProcess` on Windows. Replaced with a query. *Written from the documented API; not executed on Windows.*
- **Reviewer profile could sign the owner out.** The bridge copied the rotating OAuth credential file into a temporary profile and deleted it. A token refreshed there was lost while the original kept a spent refresh token. A refreshed credential is now written back atomically, unless the original changed concurrently (then nothing is overwritten and a warning is printed).
- **Reviewer profile dropped proxy/CA settings.** `HTTPS_PROXY`, `NO_PROXY`, `SSL_CERT_FILE`, `NODE_EXTRA_CA_CERTS` and related variables now pass through.
- **Guard missed common manifests.** Edits to `package-lock.json`, `pnpm-lock.yaml`, `go.mod`/`go.sum`, `tsconfig*.json`, `setup.py`, `Cargo.toml` and similar were accepted; `*_test.*`, `e2e/` and `cypress/` tests were not recognised. The list is wider but remains a heuristic: add project-specific files to `protected_paths`.
- **Late symlink/submodule refusal.** A repository containing any symlink blocked every ticket only after the builder had run and an attempt was spent. Now refused at `run`, before dispatch.
- **Audit trail gaps.** `retry`, `recover` and merge detection changed state without an event row.
- **One invalid queued ticket aborted every run.** Such tickets are now skipped and reported.
- **Smaller:** `run` output explains every waiting ticket; builders are told up front which edits cause rejection; a mixed PASS/INCONCLUSIVE review is no longer labelled CHANGES_REQUIRED; ledger connections are closed; malformed `commands`/`checks`/`protected_paths` give a clear error.

### Behaviour changes to be aware of

- `run` prints a `waiting` object next to `selected`.
- A failed `publish --execute` no longer always ends in BLOCKED; check the ticket's `error` field.
- An interrupted run marks in-flight tickets BLOCKED and counts as an attempt.

### Not changed

The trust model, the hard-coded minimum test matrix, zero-skip rule, state directory location and CLI permission flags are unchanged. See the audit report for the open findings on each.
