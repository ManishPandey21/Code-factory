# ADR 006: One repository, Python split into packages in place

**Status:** Accepted · **Recorded:** 2026-12-25

## Context

The factory is a Python CLI and its Next.js console, in one repository. By December 2026
`control_plane_api.py` had grown past a thousand lines and `factory.py` past nine hundred,
and those and `runtime.py` and `agent_bridge.py` each mixed unrelated concerns. The
architecture review proposed splitting them, and eventually moving everything under a
`src/` package. Existing installations, tests and documentation import the top-level modules
by name.

## Decision

- Keep one repository: the Python factory at the root, the console in `control-plane/`.
- Keep the Python standard library as the only dependency.
- Split large modules into packages beside them, one split per pull request. `core/` and
  `workspace/` (from `runtime.py`), `cli/` (from `factory.py`) and `api/` (from
  `control_plane_api.py`) moved code without edits. `providers/` moved the agent CLI specifics
  out of `agent_bridge.py` behind a new interface (ADR 005), with behaviour pinned by
  `tests/test_bridge_golden.py`.
- Each old module re-exports every name it used to define, so existing imports keep working.
  `tests/test_module_surface.py` (runtime, factory, control_plane_api) and
  `tests/test_providers.py` (agent_bridge) pin those re-exports.
- Defer the move under `src/` to a later, separate change.

## Consequences

- Code is found by concern, and each split was reviewable on its own: as a pure move, or for
  `providers/`, against golden tests.
- Re-exports keep compatibility but mean two import paths exist. A test that patches a
  moved function must patch it where it now lives.
- The root held many modules until the `src/` move ([ADR 009](ADR-009-src-package.md)).

## Alternatives considered

- **Moving everything under `src/` at once:** one huge diff, hard to review, and every import
  path changes together.
- **Separate repositories for the console and the factory:** they share a release and the
  console reads the factory's API, so splitting them adds coordination for no gain.
