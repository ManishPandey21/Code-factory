# ADR 008: The console checks every API response at runtime

**Status:** Accepted · **Recorded:** 2026-12-26

## Context

The console reads the factory's loopback API and typed each response by casting the JSON to an
interface in `lib/types.ts`. Types vanish at runtime, so a response that drifted from them, from
an older or newer factory or after a field was renamed, was trusted anyway. It then failed deep
inside a component, or rendered wrong without saying so. The architecture review recommended
validating responses instead of relying on casts.

## Decision

- Every response is checked in `lib/api.ts` before a component sees it, by one check per
  endpoint in `lib/schemas.ts`. The checks are built from about a hundred lines of helpers in
  `lib/validate.ts`, so the console takes on no new dependency.
- A check names every field of its type: the compiler refuses one that leaves a field out or
  uses a check of another type. Enum-like strings and the command maps are cast, so for those the
  compiler checks only that they are strings.
- The checks are as tolerant as the console. Extra fields pass, so the factory can add a field
  before the console uses it. Enum-like strings are checked as strings, so a new ticket state
  still renders. A missing field, a wrong type or an object where an array belongs fails.
- What the factory stores as an agent wrote it is checked leniently, so one bad answer cannot
  hide a whole screen: an INVALID planner proposal keeps only the ticket fields that have the
  right type (or none), and a failed review's acceptance-test list is dropped if malformed. The
  Agents view's run verdicts are reported by the API only when they are text.
- A failure is an `ApiShapeError` naming the endpoint and the field. The status bar shows it for
  any screen still open, the last good data stays on screen (the ticket and goal panes now keep
  it after a failed poll too), and the query is not retried at once.
- `tests/test_console_contract.py` records real responses from a factory run in
  `control-plane/lib/fixtures/api/`, including INVALID planner proposals, and fails when a
  field's path or JSON type changes. `lib/schemas.test.ts` runs every check against those
  recordings. The recordings cover the states that scenario reaches, not every possible state.

## Consequences

- Recording the responses found one real drift: a single ledger event (`audit?sequence=N`)
  has no `title`, though its type claimed one. It now has its own type, `AuditEventDetail`.
- Changing an API field means updating `types.ts`, `schemas.ts` and the recorded responses
  together. The Python test says so when one is missed.
- The checks cost one pass over each response. The responses are small, and polling is a few
  requests every few seconds.

## Alternatives considered

- **A schema library such as Zod:** well tested, but a new runtime dependency for a console that
  keeps its dependencies few and pinned.
- **Generating TypeScript types from the Python API:** the API has no machine-readable schema to
  generate from. Recording real responses gives the same protection against drift.
