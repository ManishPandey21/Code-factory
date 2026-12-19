# Working through a coordinator session

Instead of typing every `factory.py` command, you can open your application in
Claude Code Desktop or Codex Desktop and let **one coordinator session** drive the
factory. Set up the project first ([Getting started](../GETTING_STARTED.md), steps 1–2).

Before the first run, the coordinator should inspect the existing `AGENTS.md`,
`CLAUDE.md`, plugins, branch, uncommitted work, CI and test commands, and keep
your changes. Locate the installed Superpowers `test-driven-development/SKILL.md`
(with its reference files) and verify the seven primary skills in
[SKILL_ROUTING.md](SKILL_ROUTING.md). Skills from another session are not
automatically on your desktop.

## Classic coordinator prompt

For the EGM alternative, read `skills/infra-factory/SKILL.md` and follow
[EGM_WORKFLOW.md](EGM_WORKFLOW.md); it replaces the classic interview and design
stages below. The two post-implementation review lenses remain required.

```text
Read /path/to/infra-code-factory/docs/DESIGN.md, SKILL_ROUTING.md,
and MODELS_AND_AGENTS.md. You are the only coordinator for this project.
Inspect repository instructions, actual installed skills, current Git state,
and available CLI models. Use only the predefined primary skill for each stage.

Grill me only on unresolved consequential requirements. Reuse settled decisions.
Turn the agreed design into a specification and vertical JSON tickets with
acceptance criteria, owned paths and dependencies. Allocate at most two
independent tickets at a time through factory.py. Do not create fake independence
by splitting a shared migration, auth change or generated interface.

Builders and reviewer leaves do not allocate agents. Track all work in the
factory ledger. Diagnose failures before retrying. Require actual checks and
both independent review lenses at the exact candidate. Publish reviewed draft
PRs within my authorized scope. Never merge or deploy automatically.
Keep me informed of completed work, blockers, evidence and the next allocation.
```

For an existing project append: “Preserve its architecture and current work. Read
the relevant audit and source code, reproduce the selected defect, and do not
restart settled design.”

For a new project append: “Begin with the product interview and a minimal runnable
foundation, then choose two independent vertical slices.”

## Starting a project from scratch

1. Describe the product, users and a real successful user journey to the
   coordinator. Use Matt `grill-me` to settle consequential choices, `to-spec` to
   capture the agreed design, and `to-tickets` to produce vertical slices.
2. Choose the stack from the product's needs, not from this toolkit. Build a
   minimal runnable skeleton, lockfiles, a first automated behaviour test and an
   initial commit. This shared foundation is one change; do not pretend dependent
   setup tickets are independent.
3. Configure the factory ([Getting started](../GETTING_STARTED.md#2-configure)) and
   commit the setup.
4. Pick two independent vertical tickets, each with its implementation and tests
   and non-overlapping paths. Preview, then run them. Check the outcome in the
   running application as well as in tests.
5. Publish reviewed drafts. Merging stays a human step; dependent work starts only
   once its prerequisite is in the base.

For a disposable Python learning pilot, create a Git repository with a README and a
`.gitignore` containing `__pycache__/`, use the two tickets under `examples/`, and
configure a unittest discovery check that asserts at least one test was collected.
