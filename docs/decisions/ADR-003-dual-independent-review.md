# ADR 003: At least two independent review lenses per candidate

**Status:** Accepted · **Recorded:** 2026-12-25

## Context

A builder agent can be wrong in ways its own tests do not show: it can misread the ticket,
or write code that passes its tests but breaks the project's standards. One reviewer can
miss either kind of problem, and a reviewer that shares the builder's context tends to
repeat the builder's mistakes.

## Decision

- Every candidate is reviewed through at least two lenses (`review_policy.lenses`):
  **standards** (does the code follow the project's rules?) and **spec** (does it do what
  the ticket asked?). A project can add up to eight specialist lenses, selected by changed
  paths, and an independent **risk assessor**.
- Each lens runs in its own fresh clone (ADR 002), after the cold checks, and sees the
  candidate, the cold test evidence and the ticket. The builder's transcript is not in its
  clone, and its prompt tells it not to read builder transcripts or other reviews.
- Reviewer runs through `agent_bridge.py`, as `configure.py` writes them, get a disposable
  profile that receives only provider login material: no user settings, plugins, history or
  memory. A reviewer command that does not use the bridge, such as the bare default that
  `factory.py init` writes, does not get one.
- The candidate passes only if every lens returns PASS with no findings, for the exact head
  and base. Reviews must cite the tests the controller observed.
- A scripted fixture is not an independent reviewer. It can stand in for one only with an
  explicit `scripted_reviews: true`, and is then labelled (ADR 005).

## Consequences

- Each candidate costs at least two reviewer runs, plus specialists and risk.
- Reviewer independence is context hygiene, not a security boundary: same-user processes can
  still read host files.
- A risk policy can require a person for high-risk changes (ADR 004).

## Alternatives considered

- **One reviewer:** cheaper, but one blind spot decides.
- **The builder reviewing itself:** shares the builder's misunderstanding.
