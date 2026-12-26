# Infra Code Factory 0.5.0 — EGM integration candidate

A desktop-led, local coding toolkit for Claude Code and Codex. One coordinator
hands independent tickets to builders in separate Git worktrees. Each candidate
is checked in a fresh cold clone, must show its tests catch a deliberate defect,
and passes two independent reviews (standards and spec) plus any policy-selected
specialist reviews before it can become a draft PR. Nothing is merged or deployed
automatically.

Standalone Python 3.10+ source with no pip dependencies. Needs Git 2.29+, and for
real runs, logged-in Claude Code or Codex CLIs and the GitHub CLI (`gh`).

## Requirements

- Python 3.10 or newer, standard library only: there is nothing to `pip install`.
- Git 2.29 or newer.
- For real runs: a logged-in Claude Code or Codex CLI, and the GitHub CLI (`gh`) to publish
  draft PRs.
- Node 22 and npm, only for the console in `control-plane/`.

## 5-minute quick experience

See a full run before reading anything else. This needs only Python and Git: no
model, no credentials, no network.

```bash
git clone https://github.com/ManishPandey21/Code-factory.git infra-code-factory
```

```bash
python infra-code-factory/examples/quickstart.py
```

In about 15 seconds it creates a throwaway project in a temp directory and takes
the two example tickets, [DEMO-001](examples/DEMO-001.json) (a greeting function)
and [DEMO-002](examples/DEMO-002.json) (a subtotal function), through the real
pipeline:

1. `init` and a committed configuration;
2. `add` both tickets, then `run` to preview the batch;
3. `run --execute`: both build in parallel worktrees, checks run in cold clones,
   negative controls inject a defect, and both review lenses run;
4. `status`: both READY with `spec=PASS, standards=PASS`;
5. `ledger-verify`: the hash-chained event ledger is sealed;
6. `publish` preview: the draft PR it *would* open (nothing is pushed).

The builders and reviewers here are the deterministic fixture in
`tests/fake_agent.py`, so the demo shows the orchestration, not model output: the
"built" files hold a placeholder. Add `--keep` to keep the sandbox and look at the
worktrees, logs and ledger it printed.

Then watch it build a small real app: [examples/sample-app](examples/sample-app/README.md)
takes a tip calculator through two dependent tickets, with operator-owned
acceptance tests and three deliberate defects, and runs the finished app
(`python scripts/sample_app_pilot.py --agents scripted`, or `--agents claude` for
real builders and reviewers).
For a harder one, [examples/cube-solver](examples/cube-solver/README.md) builds a
Rubik's cube solver the same way (`python scripts/cube_solver_pilot.py`).

## Get started on your project

[GETTING_STARTED.md](GETTING_STARTED.md) is the single path from here:
**install → configure → first ticket → publish**.

Reference material (ticket schema, recovery commands, ledger verification,
autopilot, configuration, audits) is indexed in [docs/](docs/README.md).
For how work is divided between agents, the runner and you, with a flowchart, see
[agent flow](docs/AGENT_FLOW.md).

## What's new

- **Unreleased:** `factory.py autopilot --execute [--publish]` drives tickets through
  run, repair of routine review findings (opt-in `repair_policy.auto`) and bounded
  retries, then stops at one `inbox` of human
  decisions. It never merges, and it approves a risk gate only under a standing
  `approval_policy` committed in `.infra-factory/config.json`. `run`, `approve`,
  `publish`, `repair`, `policy-approve`, `reconcile`, `refresh` and `autopilot` refuse to execute on an
  uncommitted or locally edited configuration (planning, intake and issue linking only
  create or link tickets; every approval path is gated). Goals and a read-only planner propose
  tickets that wait for `proposal approve`/`reject`. See [autopilot](docs/AUTOPILOT.md)
  and the [control plane](docs/CONTROL_PLANE.md). Branch protection for `main` is
  described in [repository settings](docs/REPOSITORY_SETTINGS.md).
- **0.5.0:** diff-selected specialist reviews, independent risk and human-review
  gates, bounded repairs, live read-only ledger dashboard.
  [Assurance and operations](docs/ASSURANCE_OPERATIONS.md).
- **0.4.x:** durable ticket holds, duplicate-safe intake, verified skill inventories,
  EGM design handoffs, explicit provider/model configuration.

Full history: [CHANGELOG.md](CHANGELOG.md).

## Safety boundary

- The included suite runs real Git worktrees with deterministic fake workers. It
  validates orchestration, transport and rejection cases, not model quality or your
  local authentication. A real Claude/Codex pilot is an onboarding step. CI covers
  Linux, macOS and Windows on Python 3.10 and 3.14; check its results before
  relying on a platform. See [current validation](docs/VALIDATION_CURRENT.md).
- This is **not production-certified**. Same-account code is not sandboxed and
  local worktrees are not a security boundary. Beyond a local pilot, the
  [AUDIT.md production blockers](docs/AUDIT.md#production-release-blockers-and-required-acceptance)
  require isolated identities, trusted signed verification and branch protection
  with a merge queue.
- Upgrading from v0.2 or a count-only verification policy? Follow
  [hardening setup](docs/HARDENING_SETUP.md) and [named evidence](docs/NAMED_EVIDENCE.md);
  old READY receipts are not reused.

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) to set up and send a change, and the
[code of conduct](CODE_OF_CONDUCT.md). Report vulnerabilities privately as described in
[SECURITY.md](SECURITY.md), never in a public issue.

## Test the toolkit

```bash
python -m unittest discover -s infra-code-factory/tests -v
```

Tests create disposable repositories; they do not call paid model providers or publish to GitHub. See [current validation](docs/VALIDATION_CURRENT.md) for executed results and limits.

Contributors: after changing tracked files run `python3 scripts/checksums.py --write`
and commit `SHA256SUMS`; CI's `checksums` job checks it.

## Context-window management

Builder prompts are kept under a token budget with four reduction layers, recorded as
`compact_boundary` events. Optional config:
`"context": {"max_history_tokens": 24000, "breaker_failures": 3, "item_soft_cap_tokens": 4000}`.
Inspect with `factory.py context show --repo R --ticket T [--expand SEQUENCE]`. See
[context-window management](docs/CONTEXT_WINDOW.md).

## Project memory

Owner-approved markdown notes give builders the conventions, lessons and decisions of earlier
work, with staleness warnings and the `RecallMemory` / `RecordMemory` tools. Manage them with
`factory.py memory list|show|add|approve|reject|retire|verify|reindex --repo R`. See
[project memory](docs/PROJECT_MEMORY.md).

## Repository layout

The factory is a standard-library package in `src/code_factory/`, run as
`python factory.py ...`. Each module's former name in the checkout root (`factory.py`,
`agent_bridge.py`, `records.py`, `api/`, ...) is a short forwarder, so commands, configured
paths and imports keep working ([ADR 009](docs/decisions/ADR-009-src-package.md)). The
modules, grouped by job:

| Group | Modules and folders |
|---|---|
| Entry points | `factory.py` (the CLI: argument parsing and dispatch), `cli/` (publication, reconcile, refresh and the memory/goal/plan/context subcommands, re-exported by `factory.py`), `configure.py` (writes `.infra-factory/config.json`), `autopilot.py` (the supervised loop) |
| Agents and prompts | `agent_bridge.py` (runs Claude/Codex with strict routing), `providers/` (one module per agent CLI behind a common interface, plus a scripted fixture that is not an AI model), `dispatch.py`, `instructions.py`, `context_window.py`, `fence.py`, `handoff.py`, `agent_skills.py`, `skill_inventory.py`, `usage_trace.py` |
| Checks, evidence and gates | `evidence.py`, `cold_workspace.py`, `check_paths.py`, `path_safety.py`, `test_report.py`, `verification_policy.py`, `review_policy.py`, `approval_policy.py`, `repair.py`, `runtime_requirements.py` |
| Ledger and records | `migrations.py` (the ledger schema and its versioned upgrades), `records.py`, `ticket_states.py` (the allowed state transitions), `ledger_chain.py`, `ledger_view.py` (the `dashboard` API), `control_plane_api.py` (re-exports the per-feature queries in `api/`), `ticket_controls.py`, `knowledge.py` |
| Planning and intake | `planner.py`, `goals.py`, `issue_intake.py`, `egm.py` |
| Project memory | `project_memory.py`, `memory_mcp.py` |
| Shared runtime | `core/` (exceptions, configuration and its committed-config gates), `workspace/` (Git commands, worktree paths, locks, path scope, owned processes); `runtime.py` re-exports every name for existing imports |
| Folders | `src/code_factory/` (all of the above), `control-plane/` (Next.js console), `web/` (built-in dashboard page), `skills/`, `.claude/skills/` and `.agents/skills/` (agent role skills), `scripts/` (checksums and pilots), `examples/` (quickstart and the sample apps), `tests/`, `docs/` |

Configuration and environment variables: [docs/CONFIGURATION.md](docs/CONFIGURATION.md).

## Further reading

- [Decision contract](docs/DESIGN.md)
- [Seven-skill registry](docs/SKILL_ROUTING.md)
- [Model and agent allocation](docs/MODELS_AND_AGENTS.md)
- [Context-window management](docs/CONTEXT_WINDOW.md)
- [Project memory](docs/PROJECT_MEMORY.md)
- [Karpathy: source-grounded design interpretation](docs/KARPATHY.md)
Tests create disposable repositories. They do not call paid model providers or
publish to GitHub.

Licensed under the [MIT License](LICENSE).
