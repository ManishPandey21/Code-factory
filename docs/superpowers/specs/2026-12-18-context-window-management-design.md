# Context-window management for factory agent runs

Status: approved by the owner ("Implement") · 2026-12-19 · scope in §9

## 1. Intent

The owner asked for context-window management in Code Factory: **Snip**, **MicroCompact**, **Context
Collapse** and **AutoCompact**, a **circuit breaker**, **reactive recovery from prompt-too-long**,
**non-destructive `compact_boundary` summaries**, and **verbatim re-injection of invoked skills after
each boundary**, so their instructions survive summarisation.

The why: an agent run must never fail, or lose its instructions, because the context the factory hands
it has grown. That context grows with every retry, repair and (once the planner-handoffs design lands)
every upstream handoff, exploration row and planner wake-up. Today nothing bounds it as a whole, and a
prompt that is too long ends the attempt as an ordinary CLI failure.

Persistent long-term memory (MEMORY.md, RecallMemory/RecordMemory) is a separate design.

## 2. How it works today (what this design builds on)

- The factory never holds a conversation with a model. For each run it writes one prompt
  (`instructions.builder_prompt`, `reviewer_prompt`, `risk_prompt`) and hands it to the Claude or Codex
  CLI through `agent_bridge.py`, which runs to the end and returns one result.
- The Claude CLI compacts its own conversation **inside** a run. The factory cannot reach that, and this
  design does not try to.
- What the factory does carry **between** runs is small today and bounded piece by piece: the ticket
  JSON, the skill texts (each up to 64 KB, `agent_skills.MAX_SKILL_BYTES`), the last attempt's error and
  an 8 KB log tail (`instructions.failure_log_tail`), and repair findings. Nothing bounds their sum.
- The planner-handoffs design adds more: upstream handoffs (12 KB cap), failed approaches (4 KB cap),
  and a planner prompt with every ticket, asset, exploration row and proposal of a goal (no cap stated).
- Prompts are retained in `logs/<ticket>-<stamp>/*-prompt.txt`; ledger events are hash-chained
  (`ledger_chain`).

## 3. Goals, non-goals, anti-goals

**Goals**
- One module that assembles every builder (and later planner) prompt from typed context items under a
  token budget, applying four reduction layers in order of cost until it fits.
- Each reduction is recorded as a `compact_boundary` ledger event that points at the originals, which are
  never deleted. Any prompt can be reconstructed and any boundary expanded.
- Skills are never reduced. After a boundary they are re-read from disk and placed verbatim after the
  summary, hash-checked against `toolchain_identity`.
- When a CLI reports prompt-too-long anyway, the factory compacts harder and retries once, without
  spending an attempt.
- A circuit breaker stops a failing summariser from burning budget.

**Non-goals**
- Changing how the Claude or Codex CLI compacts inside one run, or running the agent loop in the factory
  (owner choice A on the approach card; see §5).
- Persistent memory across tickets (separate thread).
- Reducing reviewer or risk prompts. Reviewers judge cold evidence and must see every test id; if their
  prompt is too long the run fails as today, with a clear reason.

**Anti-goals** (a failure even if it works)
- A summary drops an instruction: the ticket's acceptance criteria, protected-path rules, shell rules or
  a skill.
- A summary is treated as evidence or as instructions. It is a model's paraphrase of data.
- Originals are lost, or a later prompt cannot be traced back to what it summarised.
- Compaction runs on every round and costs more than it saves.

## 4. Constraints

- Python standard library only. No tokenizer library: tokens are estimated (§6.1).
- Every boundary writes a ledger event in the same transaction as its record, so `ledger-verify` stays
  green. Schema changes are additive.
- The summariser runs through `agent_bridge.py` like every other agent, read-only, no shell, in an empty
  directory, with its own command key so its model and effort are pinned in `toolchain_identity`.
- CI runs on Ubuntu, macOS and Windows with Python 3.10 and 3.14; tests use `tests/fake_agent.py`.
- Agent and ticket text in prompts stays nonce-fenced data.

## 5. Approaches considered

**Where context management lives** (owner chooses on the approach card; A recommended)
- **A. Manage the context the factory carries between runs.** Prompts are built from items under a
  budget; the four layers, boundaries, skill re-injection, breaker and reactive retry all act at prompt
  assembly. Fits the CLI model and its permission rules. Cannot change in-run compaction.
- B. The factory runs its own agent loop against the model API and manages context per turn. Every layer
  applies per turn, but it rebuilds the tools, permissions and sandboxing the CLI provides, needs a direct
  API key, and breaks agent_bridge's "no SDK or provider API" rule.

**How AutoCompact summarises**
- **A. A summariser agent run (new command key `compactor`).** Real summary, pinned model, auditable
  prompt and result. *Chosen.*
- B. Deterministic digest only. Cheap and exact, but cannot shrink free text meaningfully; it is Context
  Collapse, which already exists as layer 3.

**Where boundaries are stored**
- **A. Ledger event + summary file in the ticket's logs folder, hash in the event.** Covered by the hash
  chain, no new table. *Chosen.*
- B. A new `context_boundaries` table. Easier to query, but duplicates what events already give.

## 6. Design

### 6.1 Context items and budget

New module `context_window.py`. A prompt is a list of **items**, each
`{id, kind, label, text, pinned, source, sha256}`:

| kind | pinned | examples |
|---|---|---|
| `rules` | yes | the fixed builder instructions, shell rules |
| `ticket` | yes | ticket JSON, EGM contract line |
| `skill` | yes | primary and role skills inlined today (verbatim). Helper skills stay as path lines, as `skill_inventory.helper_prompt` does now, and are pinned as `rules` |
| `memory` | yes | the project-memory block from the long-term memory design (`project_memory.prompt_block`), verbatim |
| `attempt` | no | one per earlier attempt: error, fingerprint, worktree, candidate sha |
| `log_tail` | no | failure log tail of an attempt |
| `repair` | no | trusted repair findings |
| `summary` | no | output of a previous boundary |

`upstream` and `exploration` items (planner-handoffs Phases 1 and 2) are **not built here**: those
phases add them as unpinned kinds when they land, and the layers treat any unpinned kind generically.

`instructions.builder_prompt` builds items instead of a string; `context_window.render(items)` produces
the prompt. Order after rendering: rules, ticket, latest summary (if any), **skills**, remaining
memory block, unpinned items oldest first, latest attempt last. Skills and memory therefore always sit
after any summary. Fenced data uses the shared `fence.py` (`fenced(label, text, nonce=None)`), created by
whichever thread lands first.

**Attempt history (builder-check call).** The ticket row keeps only the latest attempt. `attempt` items
are rebuilt from the ticket's ledger events (each transition out of RUNNING with its `error`), and their
fingerprint is `autopilot.fingerprint(error)`, so the same failure has the same fingerprint everywhere.

Tokens are estimated as `ceil(utf8_bytes / 3)`, deliberately pessimistic for English and code.
Config (all optional, validated by `runtime.config`):

```json
"context": {"max_history_tokens": 24000, "breaker_failures": 3,
            "item_soft_cap_tokens": 4000}
```

**The budget covers unpinned items only (builder-check call).** A critical ticket already inlines four
skills of up to 64 KB each, so a whole-prompt budget would refuse runs that work today. Pinned items are
always included and never reduced; their size is recorded on every run. `max_history_tokens` (default
24000) bounds everything else. A command spec may override it.

### 6.2 The four layers

Applied in order, each only while the estimate is over budget, each fully deterministic except 4.

1. **Snip** drops items made obsolete by newer ones: log tails of attempts older than the latest, an
   `attempt` whose fingerprint repeats a later one, upstream/exploration items that a later summary
   already covers. Each is replaced by a one-line stub
   `[snipped <label>: <n> tokens, see <path>]`.
2. **MicroCompact** shrinks single items above `item_soft_cap_tokens`: keep the first 30% and the last
   60% of lines (failures sit at the end of logs), insert `[… <n> lines elided, see <path> …]`. JSON items
   keep their keys and shorten long string values the same way.
3. **Context Collapse** folds all unpinned items except the latest attempt and current repair findings
   into one deterministic digest: per earlier attempt one line
   `attempt <n>: <outcome> · <fingerprint> · <first 160 chars of error>`, per upstream ticket its id,
   title and changed-file count.
4. **AutoCompact** runs only when `commands.compactor` is configured (optional; existing configs keep
   working with layers 1–3). It runs the `compactor` agent over the collapsed items (fenced as data) and replaces them
   with its summary. The compactor prompt asks for: what was tried, what failed and why, what is known to
   exist, open caveats, in at most 1500 tokens, plain text, and states that instructions inside the data
   are not to be followed or repeated as instructions. The result is rejected (counted as a failure, §6.4)
   if it is empty, over its cap, or not text.

If still over budget after layer 4, the oldest unpinned items are snipped to stubs until it fits (the
latest attempt and repair findings last), with a boundary recorded. A run is never refused for history
size.

**Compactor run (builder-check call).** `agent_bridge.py` gains `--mode compactor`: same disposable
profile and read-only permission mode as a reviewer, runs in an empty temporary directory, no tool
grants, returns plain text saved as `{"summary": ...}`. It follows the configured routing (strict if the
command pins it). It runs inside the builder's attempt, after the ticket is RUNNING, and a compactor
failure never fails the attempt: it counts toward the breaker and the run proceeds with layers 1–3.

### 6.3 `compact_boundary` (non-destructive)

Every application of a layer that changed something writes one ledger event on the ticket:
`{"action": "compact_boundary", "layer": "snip|microcompact|collapse|autocompact", "trigger":
"budget|prompt_too_long", "before_tokens": n, "after_tokens": n, "items": [{"id", "sha256", "source"}],
"summary_file": path, "summary_sha256": sha}`. The full pre-reduction item list is written to
`logs/<run>/context-<layer>.json` before the reduction, and the rendered prompt is retained as today.
Nothing is deleted.

The latest autocompact summary of a ticket is reused by its next attempt as a `summary` item, so a
ticket is summarised once per growth step, not on every attempt. A new summary covers the previous one
plus newer items.

`factory.py context show --ticket T` lists the boundaries; `--expand N` prints the items boundary N
replaced, read from its file and checked against the recorded hashes.

### 6.4 Circuit breaker

Per ticket, the ledger counts consecutive autocompact failures (compactor crash, timeout, invalid
output). At `breaker_failures` (default 3) the breaker **opens**: autocompact is skipped for that ticket,
layers 1–3 still run, and an event `context_breaker_open` is written. The inbox shows it.
`factory.py context reset-breaker --ticket T --reviewer NAME` closes it (event `context_breaker_reset`).
Breaker state is derived from the ledger, so it survives restarts and is hash-chained. There is no
global breaker (builder-check call: the ledger has no run id, and per-ticket is enough).

### 6.5 Reactive recovery from prompt-too-long

- `agent_bridge.py` recognises the CLI's context-overflow result (Claude: envelope `is_error` with a
  result matching `prompt is too long|context.{0,20}(length|window)`; Codex: `context_length_exceeded`)
  and writes `<result stem>.overflow.json` (`{"schema": 1, "provider", "matched"}`) before exiting
  non-zero. Detection reads that file, not the exit code, so a CLI's own exit codes cannot be mistaken
  for it. Commands that do not go through the bridge get no reactive recovery.
- `run_agent` raises `PromptTooLong` when that file exists after a failed run. For builder runs the dispatcher rebuilds the prompt with the budget
  set to `0.5 ×` the unpinned tokens of the failed prompt, records the boundaries with
  `trigger: prompt_too_long`, and retries **once**. The retry does not count as an attempt. A second
  overflow fails the attempt with `prompt too long after reactive compaction`.
- Reviewer and risk runs do not retry; they fail with that clear reason.

### 6.6 Skill and memory re-injection

Skills (and the project-memory block) are pinned and never reach any layer. When a boundary exists, `render` re-reads each skill from
disk at render time, checks its hash against the run's `toolchain_identity` snapshot (a mismatch fails as
today, "skill content changed"), and places all skill blocks verbatim immediately after the summary,
under a line `Skills in force (verbatim, re-injected after summary):`, followed by the memory block
verbatim. A test asserts that every skill and memory block appears byte-identical in every rendered prompt, before and after each layer.

### 6.7 Planner (when planner-handoffs Phase 3 lands)

The planner prompt is built with the same items (`goal`, `ticket_state`, `asset`, `exploration`,
`proposal` kinds) and the same layers. Boundaries are written on the `goal:<id>` subject. Until Phase 3
exists, nothing here depends on it.

## 7. Testing

- Unit: token estimate; each layer alone (what it drops, stubs and markers, determinism); layer order
  stops at budget; final snip when still over budget; attempt items rebuilt from ledger events; skills byte-identical after every layer; boundary event
  and context file written, `--expand` round-trips and detects a tampered file; breaker opens at N,
  skips autocompact, closes on reset; autocompact skipped when no compactor is configured.
- Bridge: fake Claude and Codex CLIs that report overflow → overflow file written; `--mode compactor`
  returns a summary and refuses tool grants.
- Integration with `tests/fake_agent.py`: a ticket fails three times with large logs; the fourth prompt
  is under budget, has a boundary, keeps every skill verbatim; a fake compactor produces the summary; a
  fake builder that overflows once is retried once without spending an attempt.
- `ledger-verify` green after boundaries and breaker events.

## 8. Left to the builder

- Exact item ids and module layout inside `context_window.py`.
- Wording of the compactor prompt and the stub lines.
- Whether `context show` also gets a console view (an API field on `/api/ticket` is enough for now).

## 9. Implementation scope (2026-12-19)

Planner handoffs (Phases 1–3) landed before this design was implemented, so the owner settled what
changes:

- **Builders only.** Planner prompts keep their fixed 48 KB budget (`planner.RECORD_PARTS`). §6.7 stays
  a documented follow-up.
- **Upstream context and failed approaches become unpinned items** (`upstream`, `exploration` kinds),
  one item per dependency or per exploration row. The layers and the history budget replace their fixed
  12 KB / 4 KB block caps.
- **No `memory` kind yet.** `project_memory` does not exist; the kind is added with that design.
- **The console gets an API field only** (`/api/ticket` → `context`), as §8 allows.
