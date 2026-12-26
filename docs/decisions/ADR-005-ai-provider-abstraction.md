# ADR 005: Agent CLIs behind one provider interface

**Status:** Accepted · **Recorded:** 2026-12-25

## Context

The factory runs builders and reviewers through local agent CLIs (Claude Code and Codex). Each
CLI has its own flags, output format and way of reporting the model that served a run. Before
this decision their specifics were interleaved in `agent_bridge.py`, so adding a CLI meant
editing the same file that enforces the safety checks.

## Decision

- `providers/` holds one module per CLI (`claude.py`, `codex.py`) behind one interface in
  `providers/common.py`. A provider says how to run its CLI and read its answer.
- Everything that must hold for every provider stays in the bridge core, so no provider can
  skip it: grant validation, the reviewer's disposable profile, the memory and skill server
  checks, strict routing with the served-model check, routing evidence, and the result file.
- When a command runs `agent_bridge.py` by absolute path, `evidence.toolchain_identity` pins
  `providers/*.py` with it, so editing a provider revokes verification. (Since ADR 009 they
  live in `src/code_factory/providers/`.)
- `providers/scripted.py` runs a fixture script instead of a model, for demos and tests. It is
  never presented as AI output: its evidence records `ai_generated: false` and model and token
  usage as not applicable. It cannot stand in for an independent reviewer without an explicit
  opt-in, and a scripted risk assessment always needs a person.
- The bridge's behaviour for Claude Code and Codex is pinned by `tests/test_bridge_golden.py`.

## Consequences

- A new CLI is a module registered in `providers/__init__.py`, plus golden cases, without
  touching the bridge's safety checks. `configure.py` must also learn it before setup offers it.
- The factory still calls local CLIs, never provider APIs directly, and embeds no credentials.

## Alternatives considered

- **Calling provider APIs directly:** would need SDKs and credentials inside the factory.
- **Keeping everything in `agent_bridge.py`:** every new CLI would edit the safety checks.
