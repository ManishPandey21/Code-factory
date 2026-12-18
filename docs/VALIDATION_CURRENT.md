# Current hardening validation

13 November 2026. Local environment: Linux, Python 3.12.14, Git 2.52.0.

| Check | Result |
| --- | --- |
| Original baseline at `4e46acb15422e0f4bd6e69c93883def9c190f575`, isolated snapshot | 181 passed |
| Main regression discovery | 206 passed in 951.489 seconds |
| Added usage-tracing suite, with ResourceWarning treated as error | 8 passed in 2.409 seconds |
| SQLite fixture cleanup subset, with ResourceWarning treated as error | 8 passed in 4.648 seconds; overlaps suites above |
| Compile all Python sources | Passed |
| `git diff --check` | Passed |
| Example verification policy | All 8 required checks validate with negative controls |
| CI workflow YAML and matrix | Parses; 3 operating systems × 2 Python versions |

The main regression run and subsequently added tracing suite cover all **214**
tests discovered before integrating the newer main branch. Counts for targeted reruns are not additive.
Full outputs: [regression log](VALIDATION_CURRENT.log) and
[tracing log](VALIDATION_USAGE.log).

Reproduce the complete suite with:

```sh
python -m unittest discover -s tests -v
python -m compileall -q .
git diff --check
```

The initial named-evidence regressions were also observed failing before the
implementation: count-only evidence, unnamed/duplicate tests and unsupported
acceptance references were accepted by the old implementation.

## Integration with main

Integrated `a780fce` while retaining its runtime-version checks, path safety,
protected command inputs, ticket-update whitelist and UTF-8 handling. All 234
combined tests passed with ResourceWarning treated as an error (four isolated
module runners, 443.449 seconds). Three additional interaction regressions passed,
for **237 unique tests** in the final suite. Compilation and diff checks passed.
Full output: [integration log](VALIDATION_MERGE.log).

The interaction tests ensure negative-control destinations remain editable while
configured check runners and mutator scripts remain protected. Independent
reviews found no remaining blocking issues after these fixes.

## Verified behavior

- Native named test identities survive normalization; counts alone cannot pass.
- A real unittest assertion passes for the candidate, fails after an isolated
  production mutation, and leaves the original candidate unchanged.
- Surviving/no-op mutations, runtime errors, unknown failure classifications,
  changed inventories, wrong failing IDs, test/config mutations and tampered
  artifacts block readiness/publication.
- Acceptance mappings reject missing, duplicate, non-passing or invented references.
- Suffix-colliding check IDs retain distinct artifacts.
- Versioned holds survive commands, stale releases fail, and event failures roll
  back hold/release state atomically; held work cannot bypass existing gates.
- GitHub intake validates source identity, previews without durable ticket writes,
  replays without resetting work, preserves source snapshots, rejects duplicates,
  and rolls back ticket/link changes together. Draft bodies reference the issue;
  linked `gh` operations pin their repository and validate returned PR URLs.
- Canonical skill TOC labels, order and anchors match headings. Both host wrappers
  and relative documentation links resolve correctly.
- Local tracing records start/finish metadata across concurrent processes and
  retains unmatched starts after a hard exit. Private arguments/content are not
  recorded. Corrupt/unavailable tracing preserves results, holds and stdout.
- Independent standards/spec reviews found issues in CI context placement,
  assertion classification, artifact naming and PR repository selection. All were
  corrected; the subsequent tracing review found no actionable defects.

## Hosted portability follow-up

The initial hosted run passed both Linux and macOS Python versions. Windows
Python 3.10 identified one fixture assertion that assumed `/` separators. It now
compares `Path.parts`, preserving the expected directory and filename on each
platform. The eight-test skill-inventory suite passes after the correction;
these tests overlap the 237-test total. The final hosted matrix is required
before merging.

## Limits

Only Linux was executed locally. GitHub Actions now runs the complete suite on
Linux, macOS and Windows with Python 3.10 and 3.14, but those hosted jobs were not
run from this workspace. POSIX-only fixtures explicitly skip on Windows.

Workers/reviewers and GitHub responses are deterministic fixtures. No live model,
authentication or GitHub publication was exercised. The mutation probe runs real
unittest assertions; it does not prove complete application coverage or semantic
quality of future operator-selected mutations. Tracing remains best-effort local
metadata and is never verification evidence or authorization.

## Planner handoffs pilot

18 December 2026, branch `planner-handoffs` at `e34d664` (full suite: 36 files,
396 passed). These were real Claude agents run through `agent_bridge.py` with strict
routing. Every agent ran on the same pinned model at medium effort. The pilot
projects are local clones of the pricing library from the earlier pilots. Nothing
was merged, published or pushed.

```sh
python3 configure.py --repo REPO --tdd-skill TDD/SKILL.md --provider claude --model MODEL \
  --effort medium --builder-command "python3 -m pytest" --apply   # adds commands.planner
python3 factory.py goal add --repo REPO --file receipts-goal.json
python3 factory.py autopilot --repo REPO --execute
python3 factory.py proposal approve --repo REPO --id RECEIPTS-001 --reviewer pilot-owner --note "..."
python3 factory.py autopilot --repo REPO --execute
```

`configure.py` added a `commands.planner` role in reviewer mode, with no shell, no
read directories and the `factory-planner` skill. It left the builder and reviewer
roles unchanged. Goal `RECEIPTS` has:

- Objective: "receipt totals and tax lines".
- Paths: `pricing` and `tests`.
- `max_tickets`: 4. `max_planner_runs` uses the default of 8.
- Three acceptance criteria: the receipt lists lines, subtotal, one tax line per rate
  and the grand total; amounts are Decimal, rounded half-up to the cent and shown as
  two-decimal strings; unit, integration and API tests cover them.

### Run 1: `repo8`, blocked by an unmerged ticket outside the goal

| Step | Result |
| --- | --- |
| `autopilot --execute` | 2 rounds in 23 s; 1 planner run; stopped quiescent with 2 **approve plan** items |
| Planner run 1 | ok; 4 turns; 21.4 s; no permission denials; 2,085 output tokens; 77,106 cache-read tokens; $0.0752 |
| Proposals | `RECEIPTS-001` "Add receipt builder with tax lines" APPROVED by pilot-owner; `RECEIPTS-002` "Expose receipt through checkout and public API" (depends on 001) PROPOSED |
| `RECEIPTS-001` | PENDING. It waits with "paths overlap unmerged/in-flight ticket(s): PRICE-002" |
| `assets` / `exploration` rows | 0 / 0 |
| `ledger-verify` | no problems |

PRICE-002 ("Print receipt lines") is left from an earlier pilot. It is READY but not
merged, and it reserves `pricing/receipt.py` and the receipt test files. The pilot
did not merge or reject it, so the approved ticket could not start.

This exposed a gap in what the planner can see. `planner_context` lists only the
goal's own tickets, and the planner reads only the base checkout. It therefore never
sees unmerged tickets outside the goal that touch the goal's paths, and it proposed
work that collides with an existing candidate. The scheduler's path reservation
still prevents conflicting candidates. Fixed afterwards: the planner's records now
list these tickets under `overlapping`, and a proposal may depend on one.

### Run 2: `repo9`, a fresh clone with no other tickets

`repo9` is a `git clone` of `repo8` main at `b194047`, with the planner configuration
and its own ledger. Its remote was removed. It was set up with `factory.py init`.

| Step | Result |
| --- | --- |
| `autopilot --execute` (1st) | 2 rounds in 22 s; 1 planner run; stopped quiescent with 2 **approve plan** items |
| Planner run 1 | ok; 3 turns; 19.9 s; no denials; 2,143 output tokens; $0.0699 |
| Proposals | `RECEIPTS-001` "Add tax rate to items and a receipt builder" (paths `pricing/core.py`, `pricing/receipt.py`, `tests/unit/test_receipt.py`) APPROVED by pilot-owner; `RECEIPTS-002` "Expose the receipt publicly and in string form, with integration and API tests" (depends on 001) PROPOSED |
| `autopilot --execute` (2nd) | 3 rounds in 174 s; stopped quiescent with `RECEIPTS-001` READY and `RECEIPTS-002` still waiting for approval |
| `RECEIPTS-001` states | PENDING → RUNNING → REVIEWING → BLOCKED → PENDING (automatic retry) → RUNNING → REVIEWING → READY; candidate `f2f3d1e`, 3 files, +118 lines; risk `medium`; all three review lenses passed |
| Attempt 1 failure | The spec reviewer ended its turn without a JSON answer, so `agent_bridge` reported "Expecting value: line 1 column 1" and the ticket was BLOCKED. The autopilot retried once, as designed, and the retry passed |
| Builder prompt context | `RECEIPTS-001` has no dependencies, so there was no upstream block. The retry prompt contained a fenced `FAILED_APPROACHES` data block listing attempt 1 |
| Builder handoff | The builder did not write the optional `.factory-handoff.json` (`handoff_json` is null) |
| `exploration` rows | 2: attempt 1 BLOCKED, with the failure summary; attempt 2 READY, verdict PASS, with an evidence digest |
| `assets` rows | 29 candidates: 3 files, 16 symbols, 10 tests; ledger event `assets` count 29 |
| `ledger-verify` | no problems |
| Agent cost | planner $0.0699; attempt 1 $0.6104 (builder, money, spec and standards); attempt 2 $0.6116 (builder, three lenses, risk); total **$1.2918**, 26,276 output tokens; no permission denials in any agent |

The upstream-context path was not exercised with real agents, because the only
approved ticket has no dependency. Approving `RECEIPTS-002` would exercise it, but
only after `RECEIPTS-001` is merged.

Each planner run leaves its read-only clone in the worktree directory
(`planner-<goal>-<stamp>`). Ticket worktrees are kept too, but the planner clone has
no later use, so this costs disk space.

Paid autopilot invocations: one on `repo8` and two on `repo9`. One extra attempt
failed before it started, because `/usr/bin/time` is missing, and cost nothing.
The logs are in the pilot scratch directory: `autopilot12a.log`,
`autopilot12-repo9a.log` and `autopilot12-repo9b.log`.
