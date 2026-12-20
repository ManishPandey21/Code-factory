# Project memory

Builders start each ticket cold. Project memory keeps the durable knowledge of earlier work (a
convention, a lesson from a failure, an owner decision, where something lives) and hands the
relevant part to each builder. Design: [2026-12-18-long-term-memory-design.md](superpowers/specs/2026-12-18-long-term-memory-design.md).

## Where it lives

`<factory home>/memory/` (by default `.git/infra-factory/memory/`), outside every worktree:

```
memory/MEMORY.md            generated index of active memories (never edit by hand)
memory/<name>.md            active memories: the only ones agents see
memory/proposed/<name>.md   agent proposals waiting for the owner
memory/rejected/, retired/  kept for history and duplicate detection
```

A memory file:

```markdown
---
name: money-rounding
description: Money is rounded half-even with decimal.Decimal; never float
type: convention
status: active
source: owner
paths: [pricing/money.py]
tags: [pricing, decimal]
created: 2026-12-18T10:40:00Z
updated: 2026-12-18T10:40:00Z
verified_sha: 918ba0b
---
`format_money` and every total use `Decimal.quantize(..., ROUND_HALF_EVEN)`.
```

`type` is `convention`, `lesson`, `decision` or `reference`. Only plain strings and one-line
`[a, b]` lists are accepted in the frontmatter. Body at most 4 KB; at most 200 active memories.

## Commands

```
factory.py memory add     --repo R --file note.md          # owner memory, active at once
factory.py memory list    --repo R [--status proposed]
factory.py memory show    --repo R --name N                # with its staleness check
factory.py memory approve --repo R --name N --reviewer NAME --note "..."
factory.py memory reject  --repo R --name N --reviewer NAME --note "..."
factory.py memory retire  --repo R --name N --reviewer NAME --note "..."
factory.py memory verify  --repo R --name N --reviewer NAME --note "..."
factory.py memory reindex --repo R
```

`verify` re-confirms a memory at the current base (resetting its staleness warning) and adopts a
hand edit. Each change is a ledger event on the subject `memory:<name>` with the file's SHA-256, so
`ledger-verify` covers memory. A file whose hash differs from its last event, or that was dropped in
without one, is left out of prompts and listed in `inbox` until the owner runs `verify`.

Changes take `memory.lock`, not the coordinator lock, so proposals can be reviewed during a run.

## What a builder gets

Before each builder run the controller scores every active, trusted memory against the ticket's
title, description, acceptance criteria and paths (BM25 on words, a bonus when a memory's `paths`
overlap the ticket's, a small bonus for conventions and decisions). The builder prompt gets one
nonce-fenced block, labelled as data that never overrides the ticket or factory rules, with the
index (4 KB cap) and up to five matching memories (8 KB cap). The names, scores and hashes of the
memories chosen are recorded in the ticket's RUNNING event. The block is a pinned `memory` item in the
builder's [context window](CONTEXT_WINDOW.md): compaction never trims it, and a reactive retry
after a prompt-too-long gets the same block and the same memory tools.

Each recalled memory carries a staleness line: its age (flagged after `memory.stale_days`, default
30), files it mentions that changed since `verified_sha`, paths that no longer exist, or a
`verified_sha` that is not in the repository. Stale memories are shown with the warning, never
dropped silently; ones whose files moved on appear in `inbox`.

Reviewers and the risk assessor never get memory: they judge the candidate cold.

## Tools

When a builder command's argv contains `--memory-snapshot {memory_snapshot} --memory-outbox
{memory_outbox}` (`configure.py` adds this to every builder), `agent_bridge.py` starts
`memory_mcp.py`, a standard-library MCP stdio server, and allows exactly two tools:

- `RecallMemory(query | name, limit?)` searches or reads active memories from a snapshot the
  controller wrote for this run. Results are fenced data with staleness lines.
- `RecordMemory(name, description, type, body, paths?, tags?)` writes a proposal to this run's outbox,
  at most five per run. It cannot write to the memory folder or choose `status` or `source`.

Claude gets the server through `--mcp-config` with `--strict-mcp-config` and
`--allowedTools mcp__factory_memory__RecallMemory mcp__factory_memory__RecordMemory`; Codex through
`-c mcp_servers.factory_memory.command=...` and `.args=...`. The server script and the modules it
imports are pinned with the other trusted tools.

Before the CLI starts, `agent_bridge.py` starts the server once itself and requires it to list both
tools; if it does not (a bad snapshot, a Python too old for its imports), the run is refused with the
server's own error instead of letting the builder run without memory. With strict routing, Claude's
stream-json `init` message is checked too: a `factory_memory` status other than `connected` fails the
run. Routing evidence records both as `memory_server: {preflight, cli_status}`.

After the run, whatever its outcome, the controller re-validates the outbox, drops text identical to
an active, proposed or rejected memory, renames a clashing name, and stores the rest under
`proposed/` with `source: agent:builder:<ticket>`. `inbox` lists each proposal with the approve and
reject commands.

Not verified here: a live Claude or Codex CLI calling these tools. The tests drive the server over
stdio and check the CLI arguments with fixture CLIs; run one authenticated pilot before relying on it.
`scripts/memory_pilot.py` is that pilot: it runs one builder through `agent_bridge.py` with a snapshot
holding a random codeword, then checks that the agent recalled it, proposed a memory, that the
proposal passes the controller's validation and (for Claude) that the transcript shows both tool calls:

```
python scripts/memory_pilot.py --provider claude --model claude-sonnet-5-5 --effort low
```

## Configuration

Optional, in `.infra-factory/config.json`:

```json
"memory": {"enabled": true, "stale_days": 30}
```

`enabled: false` keeps memory out of prompts; tools are still offered if the builder argv asks for
them, with an empty snapshot.
