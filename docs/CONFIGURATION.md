# Configuration

The factory's settings live in `.infra-factory/config.json` in the target repository, and
`run --execute` and the other execute paths refuse until that file is committed.
[GETTING_STARTED.md](../GETTING_STARTED.md) walks through creating it with `configure.py`, and
[TICKET_SCHEMA.md](TICKET_SCHEMA.md) describes tickets.

There is no `.env` file: the factory does not read one. Credentials belong to the agent CLIs
(Claude Code, Codex, `gh`), which keep their own logins. The variables below are the only
ones the factory or the console reads or acts on. A test (`tests/test_docs_env.py`) fails
when the code starts reading a variable this table does not list, or when a row names a
variable the code no longer mentions.

## Environment variables

### Factory and console

| Variable | Read by | Purpose | Default |
|---|---|---|---|
| `INFRA_FACTORY_WORKTREES` | `workspace/paths.py`, `planner.py` | Directory for builder worktrees and planner clones. When it is set, planner cleanup only sweeps clones tagged with this factory home (see [AUTOPILOT.md](AUTOPILOT.md), [RECOVERY.md](RECOVERY.md)). | `<factory home>/worktrees`, or `<repo>.factory-worktrees` beside the repository when the home is inside `.git` |
| `FACTORY_API_URL` | console (`control-plane/app/api/factory`) | Where the console's server-side proxy reaches `factory.py dashboard` ([CONTROL_PLANE.md](CONTROL_PLANE.md)). | `http://127.0.0.1:8765` |

### Agent logins forwarded to fresh reviewer profiles

Reviewers and the risk assessor run in a temporary, empty profile, so a builder's settings
cannot reach them. `agent_bridge.py` copies only these variables from your environment into
that profile.

| Variable | Read by | Purpose | Default |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | `agent_bridge.py` (Claude) | API-key login for Claude Code. | unset |
| `CLAUDE_CODE_OAUTH_TOKEN` | `agent_bridge.py` (Claude) | Subscription login from `claude setup-token`. On macOS the normal claude.ai login lives in the Keychain and does not reach a fresh profile, so set this. | unset |
| `CLAUDE_CONFIG_DIR` | `agent_bridge.py` (Claude) | Where to find the Claude login file to copy. | `~/.claude` |
| `OPENAI_API_KEY` | `agent_bridge.py` (Codex) | API-key login for Codex. | unset |
| `CODEX_API_KEY` | `agent_bridge.py` (Codex) | Codex API key; the name `codex exec` reads, and what an OpenAI key saved in Settings becomes. | unset |
| `CODE_FACTORY_CREDENTIALS` | `credentials.py` | Where model logins saved in the dashboard's Settings live. A saved login is put into a run's environment only when none of the variables above is set ([CONTROL_PLANE.md](CONTROL_PLANE.md#model-logins-settings)). | `~/.config/code-factory/credentials.json` (`$XDG_CONFIG_HOME`; `%APPDATA%\code-factory\` on Windows) |
| `XDG_CONFIG_HOME` | `credentials.py` | Base folder for the saved-login file on Linux and macOS. | `~/.config` |
| `APPDATA` | `credentials.py` | Base folder for the saved-login file on Windows. | set by Windows |
| `CODEX_HOME` | `agent_bridge.py` (Codex) | Where to find the Codex login file to copy. | `~/.codex` |
| `FACTORY_LOCAL_API_KEY` | `agent_bridge.py` (local) | API key for a local model server started with one (`vllm serve --api-key`). Passed to Codex and the `/v1/models` check, never written to evidence ([LOCAL_MODELS.md](LOCAL_MODELS.md)). | unset |
| `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY`, `ALL_PROXY` | `agent_bridge.py` | Proxy settings, forwarded so a reviewer behind a corporate proxy can reach its provider. | unset |
| `SSL_CERT_FILE`, `SSL_CERT_DIR`, `NODE_EXTRA_CA_CERTS`, `REQUESTS_CA_BUNDLE` | `agent_bridge.py` | Private CA bundles, forwarded for the same reason. | unset |

### Model overrides removed under strict routing

With `--strict-routing`, `agent_bridge.py` removes these from the agent's environment, so the
model and effort in `.infra-factory/config.json` are the ones that run. It also sets
`CLAUDE_CODE_EFFORT_LEVEL` to the configured effort and `CLAUDE_CODE_NO_MODEL_FALLBACK` to `1`.
Setting any of them has no effect on a strict run; the routing evidence lists the ones removed.

| Variable | Read by | Purpose | Default |
|---|---|---|---|
| `ANTHROPIC_MODEL` | `agent_bridge.py` | Removed. | — |
| `ANTHROPIC_DEFAULT_OPUS_MODEL` | `agent_bridge.py` | Removed. | — |
| `ANTHROPIC_DEFAULT_SONNET_MODEL` | `agent_bridge.py` | Removed. | — |
| `ANTHROPIC_DEFAULT_HAIKU_MODEL` | `agent_bridge.py` | Removed. | — |
| `ANTHROPIC_DEFAULT_FABLE_MODEL` | `agent_bridge.py` | Removed. | — |
| `ANTHROPIC_SMALL_FAST_MODEL` | `agent_bridge.py` | Removed. | — |
| `CLAUDE_CODE_SUBAGENT_MODEL` | `agent_bridge.py` | Removed. | — |
| `CLAUDE_CODE_SUBAGENT_EFFORT` | `agent_bridge.py` | Removed. | — |

### Platform

On Windows, set `PYTHONUTF8=1` (CI does) so console output with non-ASCII text does not fail
with `UnicodeEncodeError`.
