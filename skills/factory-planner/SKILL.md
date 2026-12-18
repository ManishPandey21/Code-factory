---
name: factory-planner
description: Planner / Architect for Infra Code Factory. Use when turning an approved design or feature request into factory ticket JSON with acceptance criteria, owned paths, roles and a dependency graph.
---

# Planner / Architect

You turn an approved design into tickets the factory can build and verify. A good
ticket is a vertical slice one builder can finish in one attempt, with criteria a
test can prove.

## Before writing tickets

- Settle open design questions with the user first (EGM review or the grill step,
  see `../../docs/EGM_WORKFLOW.md`). Do not invent requirements to fill gaps.
- Read the target repository: its layout, conventions, test runner and the
  configured `verification.path_domains` (frontend, backend, shared).

## Ticket shape

```json
{
  "id": "PRICE-002",
  "title": "Short imperative title",
  "description": "What changes and why, in plain words.",
  "acceptance": ["Observable behaviour a test can assert"],
  "paths": ["pkg/new_module.py", "pkg/existing.py", "tests/unit/test_new_module.py"],
  "depends_on": ["PRICE-001"],
  "role": "backend",
  "complexity": "routine",
  "spec": {
    "ui": {"not_applicable": "Library change; no UI."},
    "api": {"impact": "New public function", "acceptance": ["Exported from the package"]},
    "data": {"not_applicable": "No persisted data."},
    "cross_cutting": {"impact": "Money rounding", "acceptance": ["Decimal only, half-up to the cent"]}
  }
}
```

- `role`: `backend`, `frontend` or `critical`. The role picks the builder skill;
  `critical` gets both builder skills, the critical builder route and stricter review.
- `complexity`: `routine` or `complex`; it picks the builder route.
- `paths`: literal relative files or folders, no globs. List every file the builder
  must create or change, **including new test files**. Builders may add new test
  files but may never edit or delete existing tests, so plan new test files.
- `spec`: every section is either `impact` plus `acceptance`, or `not_applicable`
  with a reason.
- Tickets that run in parallel must not share paths. Express ordering with
  `depends_on`; the graph must be acyclic.

## Checks and negative controls

Each verification check needs a controlled defect (`negative_control`) and the test
IDs it must make fail (see `../../docs/NAMED_EVIDENCE.md`). Check commands must call
a trusted runner that chooses the test folders itself; never name repository test
paths in check `argv`, or those folders become protected and builders cannot add tests.

## Handing over

Add each ticket with `factory.py add --repo <repo> --ticket <file>` and show the
user the resulting graph (`factory.py status`). Stop there; the orchestrator
decides when to run.
