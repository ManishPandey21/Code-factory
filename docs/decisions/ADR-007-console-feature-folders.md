# ADR 007: The console groups each view's code in a feature folder

**Status:** Accepted · **Recorded:** 2026-12-25

## Context

The operator console (`control-plane/`, Next.js) has five views: Human Gate, Factory Floor,
Assembly Line, Ledger and Agents. Their components lived under `components/`, next to the
shared UI primitives and the app shell, so a folder's name did not say whether its code was
shared or belonged to one view. The architecture review recommended feature folders.

## Decision

- Each view's components, helpers and tests live in `control-plane/features/<feature>/`:
  `human-gate`, `factory-floor`, `assembly-line`, `ledger` and `agents`.
- `components/` keeps only shared code, today `ui/` (primitives) and `shell/` (providers, sidebar,
  status bar). `lib/` keeps the API client, response types and utilities.
- `app/` keeps only routes: each `page.tsx` imports its feature from `@/features/<feature>/`.
- A feature does not import from another feature. Code two features need moves to
  `components/` or `lib/`. `tests/test_console_layout.py` checks these rules for every import
  form, relative ones included.
- The move changed no component: files moved unchanged and only the page imports changed.

## Consequences

- A view's code is in one place, and shared code is visibly shared.
- Validating API responses at runtime, which the review also recommends, came as a separate
  change and lives in `lib/` ([ADR 008](ADR-008-check-api-responses.md)).

## Alternatives considered

- **Keeping `components/<view>/`:** works, but mixes per-view and shared code under one name.
- **Renaming to `apps/control-plane/`:** moves every path for no benefit to the console itself.
