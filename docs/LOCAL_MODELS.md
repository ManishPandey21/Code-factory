# Local models as coding agents

`--provider local` runs a builder, reviewer, planner or compactor on a model served on your own
machine or network by [Ollama](https://docs.ollama.com/), [vLLM](https://docs.vllm.ai/) or
llama.cpp's `llama-server`. No code or prompt leaves the machine that runs the server, and no
Claude or OpenAI login is used.

## How it works

The agent harness is the [Codex CLI](https://github.com/openai/codex) (`codex exec`), the same one
`--provider codex` uses. It reads files, edits them inside its sandbox and runs the granted
commands. Only the model is local. For each run the bridge adds `-c` overrides that define a
`factory_local` model provider and select it:

```
codex exec -c model_provider="factory_local" \
  -c model_providers.factory_local.name="Local model" \
  -c model_providers.factory_local.base_url="http://localhost:11434/v1" \
  -c model_providers.factory_local.wire_api="responses" \
  --model qwen3-coder:30b ...
```

Nothing in `~/.codex/config.toml` is needed. Reviewers run in the same disposable profile as
every other reviewer, with an empty `CODEX_HOME`: no OpenAI login is copied into it.

All three servers speak the OpenAI Responses API (`/v1/responses`) that Codex uses, and list
their models at `/v1/models`.

## Setting up a server

The model must support tool calling. Small models (under about 7B) connect and run, but tend to
misuse the tools; a coder model of about 30B, such as `qwen3-coder:30b` or `gpt-oss:20b`, is a
sensible start. Give the model a context of at least 32K tokens: Codex's instructions and the
factory's prompt use several thousand tokens before any code.

| Server | Start it | `--base-url` |
|---|---|---|
| Ollama | `OLLAMA_CONTEXT_LENGTH=65536 ollama serve`, then `ollama pull qwen3-coder:30b` | `http://localhost:11434/v1` (the default) |
| vLLM | `vllm serve Qwen/Qwen3-Coder-30B-A3B-Instruct --served-model-name qwen3-coder --enable-auto-tool-choice --tool-call-parser qwen3_coder` | `http://localhost:8000/v1` |
| llama.cpp | `llama-server -m model.gguf --alias qwen3-coder --jinja -c 65536 --port 8080` | `http://localhost:8080/v1` |

The model id the factory asks for must be the one the server lists at `/v1/models`: Ollama's
model name (`qwen3-coder:30b`), vLLM's `--served-model-name`, or llama.cpp's `--alias`. Ollama
cuts a prompt longer than its context instead of failing, so set `OLLAMA_CONTEXT_LENGTH`.

If the server needs an API key (`vllm serve --api-key ...`), export it as
`FACTORY_LOCAL_API_KEY`. The bridge then passes it to Codex (`env_key`) and to the model check,
and lets it into reviewer profiles. It never writes it to evidence.

## Configuring a project

All roles on one local model:

```
python3 configure.py --repo /path/to/project --skills-inventory inventory.json \
  --provider local --model qwen3-coder:30b --effort medium --apply
```

For vLLM or llama.cpp add `--local-base-url http://localhost:8000/v1`. Local routes mix with the
others, so a local builder can be reviewed by Claude, for example:

```
--provider claude --model claude-opus-5-5 --effort high \
  --route builder_routine=local:qwen3-coder:30b:medium
```

A route takes `ROLE=PROVIDER:MODEL:EFFORT`; a local model id may hold a colon. The effort is
`low`, `medium` or `high` (Codex's `model_reasoning_effort`). Many local models ignore it.

Each local command in `.infra-factory/config.json` carries `--base-url` in its argv, so the
endpoint is pinned in the committed configuration like the model. The bridge refuses
`--base-url` for every other provider, and refuses a URL that is not plain `http://` or
`https://` or that carries credentials, a query or a fragment.

## Strict routing and evidence

Under `--strict-routing`, before Codex starts, the bridge asks the server's `/v1/models` whether
it serves the requested model. If the server does not answer or does not list the model, the run
is refused (`outcome: routing_refused`) and no agent runs. A loopback server is reached directly,
never through `HTTPS_PROXY`.

Codex reports no per-run model usage, so, as for `--provider codex`, the routing evidence says
`served_models_verified: false`: the check shows the server offered the model, not which model
answered each request. The evidence also records:

```json
"base_url": "http://localhost:11434/v1",
"local_endpoint": {"base_url": "http://localhost:11434/v1", "loopback": true,
                   "api_key_used": false, "model_listed": true}
```

A local builder or reviewer goes through every gate an AI agent does: scope, cold checks,
negative controls, review lenses, risk and approval. A context overflow reported by Codex, vLLM
(`maximum context length`) or llama.cpp (`exceeds the available context size`) is recognised like
Codex's, so the factory compacts and retries as usual.

## Limits

- A server on another host is allowed (`https://gpu-box.lan:8000/v1`); `loopback: false` in the
  evidence shows it. Plain `http://` to another host sends code unencrypted over the network.
- Codex prints `Model metadata for ... not found` for models it does not know. It is a warning.
- Codex's sandbox needs bubblewrap on Linux, as for `--provider codex`.
- Tested here: the fake-CLI tests in `tests/test_local_provider.py`, and a live run of
  `codex-cli 0.180.0` against Ollama 0.40 with `qwen3:0.6b` and `qwen3:1.7b` on CPU. Strict
  routing, the model check and evidence worked; those small models called tools wrongly and
  finished nothing, which the factory's checks would catch.
