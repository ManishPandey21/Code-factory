# On-demand skills

Role skills (`skills/factory-*`) are put into every builder prompt. **On-demand skills** are
extra, named procedures a builder loads only when its ticket needs one, with the `Skill` tool.
Design: [2026-12-21 design](superpowers/specs/2026-12-21-skills-and-coordinator-design.md).

## SKILL.md format

```markdown
---
name: release-notes                 # required, lowercase-with-hyphens, equals the folder name
description: Write release notes from merged PRs   # required for on-demand skills, one line
license: MIT                        # optional
compatibility: Needs the GitHub MCP server         # optional
mcps: [github]                      # optional; names from skill_mcps in the config
---
The procedure, in Markdown.
```

Only a flat YAML subset is read: plain or quoted scalars, `[a, b]` lists and `- item` block
lists. `allowed-tools` and `metadata` are tolerated and ignored. Anything else (anchors,
nested maps, duplicate keys) is refused. `disable-model-invocation: true` skills can't be
on-demand skills.

## Configure

```bash
python3 configure.py --repo R ... --on-demand-skill /abs/path/release-notes/SKILL.md --apply
```

This writes `on_demand_skills` into `.infra-factory/config.json`, grants builders read access to
each skill's folder, and adds `--skill-catalog {skill_catalog} --skill-outbox {skill_outbox}` to
builder commands. MCP servers that skills may declare are listed by hand:

```json
"skill_mcps": {
  "github": {"command": "github-mcp-server", "args": ["stdio"], "env_keys": ["GITHUB_TOKEN"]}
}
```

A skill that names a server missing from `skill_mcps` makes the configuration fail to load.

## What a builder gets

`agent_bridge.py` starts `skill_mcp.py` (server `factory_skills`) next to the memory server and
grants exactly two tools:

- **`Skill(name)`**: the tool's description lists every on-demand skill with its description.
  The call returns the skill's body as standing guidance. The body is re-checked against the
  SHA-256 the controller recorded when the run started, so an edit during the run is refused.
- **`SkillTool(skill, tool, arguments)`**: forwards a call to an MCP server that `skill`
  declares, as `server.tool`. It is refused until `Skill(skill)` has been called in this run.
  Invoking the skill starts its servers and lists their tools with their input schemas. Child
  servers get only `PATH`, the basic OS variables and the registry's `env_keys`. Results are
  fenced as data. There are at most 200 calls per run.

Tools are forwarded through one gateway because Claude Code doesn't reliably re-list tools
when a server announces new ones in the middle of a session.

## Surviving compaction

After the run the controller records `skills_invoked` on the ticket (skills, call counts).
Every later prompt for that ticket (retry, repair) pins each invoked skill as a `skill` item.
Pinned items are never compacted, and they're re-read with the same SHA check as role skills.
A skill removed from `on_demand_skills` since then is left out. Within one CLI run, the
skill body is a tool result, so the CLI's own compaction applies to it.
