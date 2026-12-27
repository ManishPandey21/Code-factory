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
| `providers/local.py` | A local model (Ollama, vLLM, llama.cpp) through the Codex CLI: endpoint check, `-c` model-provider config, `/v1/models` check under strict routing. See [LOCAL_MODELS.md](LOCAL_MODELS.md) |
| `providers/scripted.py` | A deterministic fixture script that stands in for an agent. It is not an AI model (see below) |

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
| `is_ai` | `False` only for the scripted fixture. The core then refuses model, effort, routing and tool flags and always writes routing evidence that says no model ran |
| `check_request(a)` | Under strict routing, raise `RoutingError` for a model or effort the CLI cannot honour exactly |
| `missing_login_warning(source, env)` | A warning when no login reaches a reviewer profile, or `None` |
| `overflow(data)` | The text that shows a context overflow, or `None` |
| `execute(a, prompt, env, evidence, mcp_folder)` | Run the CLI once. Return `Outcome(code=N)` for a failure or an overflow, or `Outcome(output=text, served=usage)` |

## Trusted tools

When a command runs `agent_bridge.py` by absolute path, `evidence.toolchain_identity` pins every
`src/code_factory/providers/*.py` along with the bridge. The bridge's name in the checkout root
forwards to `src/code_factory/agent_bridge.py`, and both are pinned, with `_moved.py` and the
package's `__init__.py` (ADR 009). Editing a provider module therefore revokes verification,
just as editing the bridge does.

## Tests

- `tests/test_bridge_golden.py` runs the bridge against fake CLIs for 17 provider, mode and
  routing cases. It compares the exact argv, environment, stdin, exit code, output and files
  written against `tests/fixtures/bridge-golden.json`, which was recorded before the move.
- `tests/test_providers.py` checks the interface contract and the old names. It also checks that
  a provider returning another model's usage still fails strict routing, and that provider
  modules are pinned.

## The scripted provider

`--provider scripted --script FIXTURE` runs a fixture script in place of an agent CLI. Use it to
prove a project's tickets, verification, review, risk and approval gates end to end without a
signed-in CLI, as `scripts/sample_app_pilot.py --agents scripted` does. A scripted run is never
presented as an AI result:

- The bridge runs `python FIXTURE MODE` in the agent's folder, with the prompt on stdin. Its stdout
  is the final answer: a summary for a builder, the review JSON for a reviewer. Its stderr goes
  to the run log, and a nonzero exit fails the run like a failed CLI. A reviewer fixture runs in
  the same disposable profile an AI reviewer gets. The factory's timeout and stop apply as they
  do to any agent command.
- It takes no `--model`, `--effort`, `--strict-routing`, `--read-dir`, `--allow-command`, memory
  or skill flags, no `--evidence-file` and no `--mode compactor`. The bridge refuses each one, so a configuration cannot claim a model or a tool
  sandbox for a fixture. `--script` must be an existing absolute file and not a symlink. It is
  pinned with the other trusted tools, so editing it revokes verification, and a fixture that
  changes during its own run fails the run.
- It always writes routing evidence with `provider: scripted`, `ai_generated: false`,
  `model: not_applicable`, `token_usage: not_applicable` and the fixture's path and SHA-256. It
  writes no model name, usage or cost. The receipt always sits at `<result stem>.routing.json`,
  where the factory looks. The factory requires it for a command it recognises as scripted
  (`"provider": "scripted"` or `--provider scripted` in argv), and rejects a scripted receipt
  from any other command, so a disguised scripted command fails instead of passing as AI work.
  Verification later checks again that each scripted review and risk assessment still carries
  its receipt.

In `.infra-factory/config.json` a scripted command sets `"provider": "scripted"` and leaves
`model` and `effort` empty. It still goes through every gate: scope, cold checks, negative
controls, review lenses, risk and approval.

```json
"backend": {"argv": ["python3", "/abs/agent_bridge.py", "--provider", "scripted", "--mode", "builder",
                     "--script", "/abs/fixture.py", "--prompt-file", "{prompt_file}",
                     "--result-file", "{result_file}"],
            "stdin_prompt": false, "provider": "scripted"}
```

A fixture is not an independent reviewer:

- A scripted `reviewer`, `reviewer_<lens>` or `risk_assessor` command is refused unless the
  configuration sets `"scripted_reviews": true`, in plain sight in the committed configuration.
  Use that only for demos and tests.
- A risk assessment made by a fixture always needs a person (`requires_human`), whatever level
  it reports. The standing approval policy never signs off a candidate whose risk assessment
  or any review lens came from a fixture.
- Scripted review lenses on their own do not add a human gate. With `scripted_reviews: true`, a
  candidate whose lenses were all scripted and whose risk gate (if any) passes reaches READY,
  labelled. That is the point of a demo; keep the setting out of real projects.
- A published draft PR names each review and risk assessment that came from a fixture, and the
  sample-app pilot prints which reviews were scripted.

`tests/test_scripted_provider.py` covers the bridge, the configuration rules, the routing
evidence, the risk and approval rules and the draft PR notice.

