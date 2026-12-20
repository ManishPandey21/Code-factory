# Context-window management for builders

A builder's prompt is assembled from typed **items** under a token budget. When the
unpinned items are over budget, four layers reduce them, cheapest first, until the
prompt fits. Every reduction is recorded in the ledger as a non-destructive
`compact_boundary`: the originals stay on disk and can be read back.

Design: [the spec](superpowers/specs/2026-12-18-context-window-management-design.md).

## Items and the budget

The token estimate is `ceil(len(text.encode('utf-8')) / 3)`.

- **Pinned** items are always included and never reduced: `rules`, `ticket`, `skill` and
  `memory` (the [project-memory](PROJECT_MEMORY.md) block, rendered verbatim after the skills).
- **Unpinned** items are the history: `summary`, `attempt`, `log_tail`, `repair`,
  `upstream` (dependency handoffs) and `exploration` (failed approaches).
- The budget (`max_history_tokens`) covers unpinned items only, each counted as it is sent:
  `item_cost` is the token estimate of the item's fenced block (preamble, `<<DATA ...>>` and
  `<<END ...>>` lines included) plus one for the newline that joins it. The latest summary is
  costed under its `SUMMARY` fence. Pinned items, including the already-fenced `memory` block,
  are not counted against the budget. The counted cost is never below the rendered size, so the
  final render fits whenever the counted history does; one more snip pass after the main loop is a
  safeguard that, by that invariant, does not change the result. A history still over budget after
  every item is snipped is sent as is and recorded. Fence lines are part of the count from this
  version on: `compact_boundary` `before_tokens`/`after_tokens` and `context_budget.unpinned_tokens`
  changed meaning (they now include fence lines), and ledger rows written before count text only.
- Every unpinned item and every summary is rendered inside a `fence.fenced` block, so
  nothing in it reads as an instruction.
- The pinned ticket JSON (`ticket:json`, `meta.data`) is fenced as a `TICKET` data block at render
  time, so a ticket description cannot close its own fence; the item's text and sha256 are
  unchanged. The handoff and EGM lines stay unfenced controller instructions. Reviewer and risk
  prompts fence the ticket the same way.

## The four layers

1. **Snip.** An old item becomes a stub: `[snipped <label>: <n> tokens, see <path>]`.
   Items a summary already covers are snipped first. The latest attempt is snipped last.
2. **MicroCompact.** A large log or JSON item loses its middle: `[… <n> lines elided, see <path> …]`.
   A single enormous line is cut by characters, so a minified bundle still shrinks.
3. **Context Collapse.** Earlier attempts become one line each:
   `attempt <n>: <outcome> · <fingerprint> · <first 160 chars of error>`.
4. **AutoCompact.** The compactor model summarises what was collapsed (at most 1500
   tokens). The summary is stored as a file and recorded with its hash.

A tiny budget (even `max_history_tokens: 1`) never refuses a run: every unpinned item
ends up as a stub and the latest attempt goes last.

After a boundary, the skills are re-injected verbatim under
`Skills in force (verbatim, re-injected after summary):`. A skill edited since the run's
toolchain snapshot fails the run with "skill content changed" instead of shipping a
different skill.

## Configuration

All keys are optional; each must be a positive integer and unknown keys are refused:

```json
"context": {"max_history_tokens": 24000, "breaker_failures": 3, "item_soft_cap_tokens": 4000}
```

A builder command may set its own `max_history_tokens`, which overrides the config for
that builder.

## Boundaries and expand

Each boundary event records `layer`, `trigger` (`budget`, or `prompt_too_long` on the reactive retry), `before_tokens`,
`after_tokens`, `items` (the id and sha256 of each replaced item), `context_file` and
`context_sha256`, and `summary_file` and `summary_sha256` for AutoCompact. An AutoCompact
boundary also records `covers`: the ids of the items its summary stands for. Files are
written under `logs/<ticket>-<stamp>/` as `context-<k>-<layer>.json` and, for AutoCompact,
`context-<k>-summary.txt`. They are never overwritten.

```bash
python factory.py context show --repo /path/to/project --ticket T-1
python factory.py context show --repo /path/to/project --ticket T-1 --expand 42
```

`show` prints the breaker state and every boundary with its ledger `sequence`.
`--expand SEQUENCE` prints the items that boundary replaced, as they were before the
reduction. It reads the context file only if it is a regular file (not a link) under the
state directory's `logs/`, and checks the file's sha256 and then each item's sha256
against the ledger. Any mismatch fails with `Context file does not match boundary <seq>`.

The console API returns the same data: `/api/ticket` has
`context: {breaker: {open, failures}, boundaries: [...]}`. There is no console UI for it yet.

## Circuit breaker

Each failed compactor run (an error, an empty or non-string summary, or one over 1500
tokens) is recorded as `autocompact_failed`. A successful AutoCompact resets the count.
After `breaker_failures` failures in a row the breaker opens (`context_breaker_open`):
the compactor stops being called, and layers 1 to 3 still run. An open breaker shows in
`inbox` as **context breaker open** while the ticket is not READY, MERGED or REJECTED. A
compactor interrupted by a stop signal is not counted as a failure. Close it, after fixing the compactor, with:

```bash
python factory.py context reset-breaker --repo /path/to/project --ticket T-1 --reviewer "NAME"
```

The reviewer name is required and is recorded as `context_breaker_reset`.

## Reactive retry

If the CLI reports that the prompt was too long, the factory retries the builder once
with harder compaction, without spending an attempt. Claude overflow is an `is_error`
result matching `prompt is too long|context.{0,20}(length|window)`; Codex overflow is
output containing `context_length_exceeded`. The bridge writes
`<result stem>.overflow.json` as the marker.

The retry budget is half of the unpinned tokens (as costed above) actually sent in the failed prompt,
after reduction, not of the raw history. A second overflow fails the attempt with
`prompt too long after reactive compaction`, and so does a retry that would not send
fewer unpinned tokens than the failed prompt: the builder is not run again on the same
prompt. A compactor that failed on the first prompt is not run again for the retry.

## Compactor setup

AutoCompact runs only when `commands.compactor` is configured. `configure.py --provider claude`
adds one using Sonnet 5.5 (`claude-sonnet-5-5`) at low effort. Pass
`--route compactor=claude:claude-opus-5-5:low` for Opus 5.5, or `--no-compactor` to leave it out.
It uses the same bridge in `--mode compactor`, which gets no tool grants:

```json
"commands": {
  "compactor": {
    "argv": ["python3", "/path/to/agent_bridge.py", "--provider", "claude", "--mode", "compactor",
             "--model", "{model}", "--effort", "low", "--strict-routing",
             "--prompt-file", "{prompt_file}", "--result-file", "{result_file}"],
    "stdin_prompt": false,
    "provider": "claude",
    "model": "your-model-id",
    "effort": "low"
  }
}
```

A command with `--strict-routing` must carry `provider`, `model` and `effort` that match its
argv, or the config does not load. Put the pinned model ID in `model` (`configure.py` writes it for you).

Without it, layers 1 to 3 still run. Its runs are logged as `compactor-<k>-*` files, and
its routing evidence as `compactor_routing`. A summary file that was deleted or edited
between attempts is not reused: the run goes on and `context_summary_unusable` is recorded,
once per summary file.

## Ledger events

`compact_boundary`, `context_budget` (pinned and unpinned tokens against the budget, plus `rendered_unpinned_tokens`, measured
from the final render; ledgers written before it existed lack the field),
`autocompact_failed`, `context_breaker_open`, `context_breaker_reset`, `compactor_routing`
and `context_summary_unusable`. They are written inside the transaction that writes the
ticket record, so `ledger-verify` stays green.

## Scope

Builders only: planner prompts keep their fixed 48 KB budget. Upstream handoffs and failed
approaches are unpinned items. The project-memory block is a pinned `memory` item, and the
reactive retry keeps it and the memory tools. The console gets an API field
only. See the spec's section 9.
