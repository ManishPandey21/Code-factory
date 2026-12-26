# Documentation index

New here? Run the [5-minute quick experience](../README.md#5-minute-quick-experience),
then follow [Getting started](../GETTING_STARTED.md). Everything below is reference.

## Using the factory

| Page | Read it when |
|---|---|
| [Getting started](../GETTING_STARTED.md) | Setting up a project: install → configure → first ticket → publish. |
| [Ticket schema](TICKET_SCHEMA.md) | Writing or validating a ticket JSON file. |
| [Repository settings](REPOSITORY_SETTINGS.md) | Applying branch protection to `main`, the required CI checks and the security settings (owner). |
| [Releasing](RELEASING.md) | Version numbers, the CHANGELOG layout and how a release is cut and tagged. |
| [Contributing](../CONTRIBUTING.md) | Set-up, what a change must include, the checks to run, and how pull requests are reviewed. |
| [Security policy](../SECURITY.md) | Supported versions, how to report a vulnerability privately, what is in scope. |
| [Code of conduct](../CODE_OF_CONDUCT.md) | Contributor Covenant 2.1 and how to report a conduct problem. |
| [Recovery commands and limits](RECOVERY.md) | A ticket is BLOCKED or stuck, the lock is stale, or you need to know where state lives. |
| [Ledger verification](LEDGER.md) | Checking the hash-chained event ledger, pinning its head. |
| [Ledger migrations](LEDGER_MIGRATIONS.md) | Upgrading the ledger schema, the refusals, backups and how to restore one. |
| [Coordinator session](COORDINATOR.md) | Driving the factory from Claude Code or Codex Desktop; starting a project from scratch. |
| [Agent flow](AGENT_FLOW.md) | Who does what: coordinator, planner, builders, checks, reviewers, gates and automatic repair, with a flowchart. |
| [Autopilot](AUTOPILOT.md) | Running tickets unattended to a single inbox of human decisions; goals and the planner. |
| [Ticket controls](TICKET_CONTROLS.md) | Holds, releases and idempotent adds. |
| [Issue intake](ISSUE_INTAKE.md) | Creating tickets from GitHub Issues and keeping the link. |
| [Usage tracing](USAGE_TRACING.md) | Inspecting the local per-invocation usage store. |
| [Project memory](PROJECT_MEMORY.md) | Giving builders owner-approved notes from earlier work; reviewing memory proposals. |
| [On-demand skills](ON_DEMAND_SKILLS.md) | Letting builders load named skills (and their MCP tools) with the `Skill` tool. |
| [Agent providers](PROVIDERS.md) | How the bridge runs Claude Code, Codex and the scripted fixture through one provider interface, and what stays in the core. |
| [Decision records](decisions/README.md) | Why the factory is built the way it is: the ledger, worktrees, dual review, human merge, providers, module layout and console folders. |

## Configuration

| Page | Read it when |
|---|---|
| [Configuration](CONFIGURATION.md) | Where settings live, and every environment variable the factory and console read. |
| [Hardening setup](HARDENING_SETUP.md) | Writing the mandatory verification policy; migrating from v0.2. |
| [Named evidence](NAMED_EVIDENCE.md) | Configuring named test reports and negative controls. |
| [Assurance and operations](ASSURANCE_OPERATIONS.md) | Specialist reviews, risk and human-review gates, manual and automatic repair, the live dashboard. |
| [Models and agents](MODELS_AND_AGENTS.md) | Choosing providers, models and effort per role. |
| [Context-window management](CONTEXT_WINDOW.md) | Builder prompt budgets, compaction layers, the circuit breaker. |
| [Skill routing](SKILL_ROUTING.md) | The seven primary skills and when each is used. |
| [Skill profiles](SKILL_PROFILES.md) | Verified skill inventories and builder helpers. |
| [EGM workflow](EGM_WORKFLOW.md) | Design-to-implementation handoffs with approved design records. |
| [Local hardening](LOCAL_HARDENING.md) | Path recognition, UTF-8 handling, trusted roots. |

## Design and architecture

| Page | Topic |
|---|---|
| [Design](DESIGN.md) | The decision contract. |
| [Control Plane](CONTROL_PLANE.md) | Roles, the read-only console, how agents get their skills, ledger integrity. |
| [Assurance design](ASSURANCE_DESIGN.md) | Why the assurance gates are shaped as they are. |
| [Karpathy](KARPATHY.md) | Source-grounded design interpretation. |

## Audits, reviews and validation

| Page | Topic |
|---|---|
| [Audit](AUDIT.md) | Production release blockers. Read before any unattended use. |
| [Architecture review of 23 Dec 2026](ARCHITECTURE_REVIEW_2026_12_23.md) | The architecture and code review: each finding's verdict, the three reliability fixes, and the phased plan for the restructuring it recommends. |
| [Audit of 22 Dec 2026](AUDIT_2026_12_22.md) | The repository-health audit: what was valid, what was fixed, and what was not adopted, and why. |
| [Audit of 20 Dec 2026](AUDIT_2026_12_20.md) | The 15 findings of that audit, their validated verdicts, fixes and tests. |
| [Audit v0.4.0](AUDIT_V040.md), [Reference audit](REFERENCE_AUDIT.md) | Earlier audits. |
| [ARTEX review](ARTEX_REVIEW.md), [Machinist review](MACHINIST_REVIEW.md) | Comparisons that shaped autopilot and ticket controls. |
| [Current validation](VALIDATION_CURRENT.md) | What has been executed and its limits. |
| [Validation](VALIDATION.md), [v0.4.0](VALIDATION_V040.md), [v0.4.1](VALIDATION_V041.md), [v0.4.2](VALIDATION_V042.md), [v0.5.0](VALIDATION_V050.md), [hardening](VALIDATION_HARDENING.md) | Historical validation records. |

Release history: [CHANGELOG](../CHANGELOG.md).
