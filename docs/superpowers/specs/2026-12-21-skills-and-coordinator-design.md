# On-demand skills and coordinator fan-out

21 December 2026. Closes the **skill** and **coordinator** gaps from the six-requirement
audit. Code-factory keeps its architecture: the Claude (or Codex) CLI runs the agent loop and
the factory controls what each run may see and do. New tools reach agents the same way the
memory tools do: a small stdlib MCP server per run, started by `agent_bridge.py`, granted by
exact `--allowedTools` rules, with the controller reading the results back after the run.

## 1. Skills

### 1.1 Full SKILL.md frontmatter

`skill_inventory.manifest(path)` parses a strict, flat YAML subset and returns:

| Key | Type | Rule |
|---|---|---|
| `name` | string | required, `[a-z0-9-]{1,64}`, must equal the folder name |
| `description` | string | required for on-demand skills, one line, at most 1024 characters |
| `license` | string | optional |
| `compatibility` | string | optional, at most 500 characters |
| `mcps` | list of strings | optional; names from the owner's `skill_mcps` registry |
| `disable-model-invocation` | `true`/`false` | unchanged meaning |
| `allowed-tools`, `metadata` | any | tolerated, not interpreted |

Lists may be `[a, b]` or a `- item` block. Anything else (anchors, nested maps, quoted keys)
is refused, as today. `metadata()` keeps its signature and calls `manifest()`.

### 1.2 The `Skill` tool

New `skill_mcp.py` (server `factory_skills`) for builder runs, when the builder command has
`--skill-catalog {skill_catalog} --skill-outbox {skill_outbox}`:

- **Catalog.** The controller writes a per-run JSON catalog of the skills the owner listed in
  config `on_demand_skills` (absolute SKILL.md paths): name, description, license,
  compatibility, mcps, path and SHA-256. User-invoked-only skills are excluded. The tool's
  description lists every name and description so the model can pick one.
- **`Skill(name)`** re-checks the file's SHA, returns the body fenced as `skill` data with a
  "standing guidance for the rest of this ticket" header, and appends the name to the outbox.
  Its folder is already readable through `--read-dir`.
- **Survives compaction.** After the run the controller records the invoked skills on the
  ticket (`skills_invoked` event). Every later prompt for that ticket (retry, repair) adds
  each invoked skill as a **pinned** `skill` item in `context_window`, re-read with the same
  SHA check as role skills, so compaction never drops it. Within one CLI run the body is a tool
  result; the CLI's own compaction is outside the factory's control (documented).

### 1.3 Unlocking a skill's MCP tools

The owner registers MCP servers once in config `skill_mcps`
(`{"github": {"command": "...", "args": [...], "env_keys": [...]}}`). A skill's `mcps`
entries must name registry entries; unknown names make the skill unavailable (recorded).

Claude Code does not reliably act on `notifications/tools/list_changed` mid-session, so the
server does not add tools dynamically. Instead:

- `Skill(name)` starts that skill's MCP servers (stdio children of `skill_mcp.py`), lists
  their tools and returns their names and input schemas with the skill body.
- **`SkillTool(skill, tool, arguments)`** forwards one call to that child, only if `skill` was
  invoked in this run and declares the server. Before invocation every call is refused.
- Each forwarded call is logged to the outbox (server, tool, argument keys, ok/error).

So the unlock is enforced by the controller's own server, not by the model's good behaviour.
Children inherit only `PATH` plus the registry's `env_keys`.

## 2. Coordinator

### 2.1 Programmatic: `RunParallel`

New `coordinator.py`:

```python
run_parallel(repo, home, c, tasks, limit=None) -> list[WorkerResult]
```

A task is `{id, prompt, mode: "research" | "review", model?, effort?}`. Each worker is an
**isolated** read-only agent run through `agent_bridge.py --mode reviewer` (plan permission
mode, no edits, no memory or skill tools, no nested agents) in its own cold checkout of the
base ref and its own log folder. Results come back in task order with `ok`, `answer`, `error`,
`log`. One failing worker never fails the others. `limit` defaults to config
`coordinator.max_workers` (default 2, allowed 1-2: the controller already runs at most two agent
CLIs at once, `runtime.CLI_SLOTS`). CLI: `factory.py fan-out --tasks
tasks.json` prints the results as JSON.

Code changes still go through tickets (`factory.py run`, already a programmatic fan-out with
`max_parallel` 1-2, worktrees, review and verification). Fan-out workers never write.

### 2.2 LLM-driven: `Agent` tool + system segment

New `coordinator_mcp.py` (server `factory_coordinator`) for the coordinator session:

- **`Agent(description, prompt, mode)`** runs one worker via `run_parallel` and returns its
  answer. Several `Agent` calls in one turn run concurrently up to `max_workers`.
- **Depth guard.** Workers get `FACTORY_AGENT_DEPTH = parent + 1` and are started with
  `--strict-mcp-config`, so the coordinator server is never in their config. The server
  itself also refuses when `FACTORY_AGENT_DEPTH >= coordinator.max_depth` (default 1).
- **System segment.** `instructions.coordinator_segment(c)` is the coordinator's standing
  rules: decompose, delegate research/review to `Agent`, code changes only as tickets, never
  merge. `factory.py coordinator --print-config` writes the MCP config and segment file and
  prints the command: `claude --append-system-prompt "$(cat segment)" --mcp-config ...`.

## 3. Not in scope

Plan-mode flip, an Agent tool for builders, and `agentcore` Session/Resume (separate work).

## 4. Tests

Unit tests for the frontmatter parser, both MCP servers over stdio (fake child MCP server),
the depth guard, pinned re-injection of invoked skills, and `run_parallel` with the fake
agent from `tests/fake_agent.py`.
