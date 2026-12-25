# Agent providers

`agent_bridge.py` runs every builder, reviewer and compactor. The parts that differ between
agent CLIs live in `providers/`, one module per CLI, behind one interface
(`providers.common.Provider`). Configurations don't change: `--provider claude` and
`--provider codex` behave exactly as before.

| Module | What it holds |
|---|---|
| `providers/common.py` | The `Provider` interface and its `Outcome`, `RoutingError`, CLI lookup, output streaming, overflow markers, and the memory and skill MCP server commands |
| `providers/claude.py` | Claude Code (`claude -p`): full-model-id check, effort and settings caps, model-override removal, transcript, served-model report, permission rules |
| `providers/codex.py` | Codex (`codex exec`): effort check, `-c` config, streamed output, last-message file |

## What stays in the bridge core

A provider says how to run its CLI and how to read its answer, including the CLI-specific parts
of strict routing: Claude's model-override removal, `maxEffortLevel` cap check and `--effort`
flag, and Codex's effort setting. The checks every provider needs stay in `agent_bridge.py`, so
no provider can skip them:

- grant validation (`--read-dir`, `--allow-command`, memory and skill tools)
- the reviewer's disposable profile: which environment keys pass, which login file is copied, and
  writing back a refreshed login
- the memory and skill server preflights
- under `--strict-routing`: requiring an effort, calling the provider's request check, the
  served-model check (`check_served`), refusing a run whose provider normally reports model usage
  but reported none, and writing the routing evidence file
- refusing stale result, marker and evidence paths, refusing a changed prompt, and writing the
  result file

## The interface

| Member | Meaning |
|---|---|
| `name`, `label` | The `--provider` value, and the name used in messages |
| `auth_keys` | Environment variables that carry its login into a reviewer profile |
| `config_env`, `config_default`, `credential_name` | Where its config folder and login file are, so the reviewer profile can copy the login |
| `reports_served_models` | Whether the CLI reports per-model usage. If not, evidence records `served_models_verified: false` |
| `check_request(a)` | Under strict routing, raise `RoutingError` for a model or effort the CLI cannot honour exactly |
| `missing_login_warning(source, env)` | A warning when no login reaches a reviewer profile, or `None` |
| `overflow(data)` | The text that shows a context overflow, or `None` |
| `execute(a, prompt, env, evidence, mcp_folder)` | Run the CLI once. Return `Outcome(code=N)` for a failure or an overflow, or `Outcome(output=text, served=usage)` |

## Trusted tools

When a command runs `agent_bridge.py` by absolute path, `evidence.toolchain_identity` pins every
`providers/*.py` beside it along with the bridge. Editing a provider module therefore revokes
verification, just as editing the bridge does.

## Tests

- `tests/test_bridge_golden.py` runs the bridge against fake CLIs for 17 provider, mode and
  routing cases. It compares the exact argv, environment, stdin, exit code, output and files
  written against `tests/fixtures/bridge-golden.json`, which was recorded before the move.
- `tests/test_providers.py` checks the interface contract and the old names. It also checks that
  a provider returning another model's usage still fails strict routing, and that provider
  modules are pinned.
