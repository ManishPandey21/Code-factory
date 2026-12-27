# Specialist review, risk, repair and live status

## Configure Claude or Codex

Existing configurations keep their standards/spec reviews. To opt in, copy and
adapt [review-policy.json](../examples/review-policy.json) to your project. Then
run the usual `configure.py` with `--review-policy /path/to/review-policy.json`:

```bash
python /path/to/Code-factory/configure.py --repo /path/to/project \
  --tdd-skill /installed/test-driven-development/SKILL.md \
  --provider codex --model YOUR_MODEL_ID \
  --review-policy /path/to/review-policy.json
```

Use `--provider claude --model YOUR_FULL_CLAUDE_MODEL_ID` for Claude. The existing
`--skills-inventory` option can replace `--tdd-skill`. Preview first, then use
`--apply` and review/commit the project configuration. Existing backup handling
still applies. Overrides such as `--route reviewer_security=claude:MODEL:high`
and `--route risk_assessor=codex:MODEL:high` choose a provider per role. No model
IDs or authenticated providers are assumed by the example.

Specialist names map to `commands.reviewer_NAME`. At most eight are supported.
Missing command mappings fail before dispatch; a specialist never silently uses
the generic reviewer. Each selected reviewer gets a separate cold Git copy and
fresh bridge profile. Standards and spec remain mandatory. Matching uses actual
changed paths, including deleted paths, with case-sensitive Python `fnmatch`
globs: `*` can cross `/`, and `**/auth/**` does not match root `auth/`, so list both
when needed. The example is a starting point, not a universal security policy.

## Independent risk and human review

When `review_policy.risk` is configured, a separate `risk_assessor` reads the
candidate and ticket without builder transcripts or review conclusions. Its
structured assessment names the exact head/base and every changed file. The
controller raises its result to meet configured minimum/path floors; critical
tickets always have critical risk. An assessor may request a human even at low
risk. `human_review_levels` must include every level above its lowest threshold.

A passing candidate requiring a human enters `AWAITING_HUMAN`, reserves its paths,
and cannot publish. `run --execute` exits successfully when work has reached READY
or AWAITING_HUMAN; this does not imply human approval. Inspect `status`, the diff,
checks, all lenses and risk rationale, then an authorized human can attest:

```bash
python factory.py approve --repo /path/to/project --ticket TICKET-001 \
  --head EXACT_CANDIDATE_SHA --risk-digest EXACT_RISK_DIGEST \
  --reviewer 'Human name' --note 'What was reviewed and why the risk is accepted'
```

Take the digest from `review_json.risk.digest` in `status`. Approval rechecks the
candidate, base, config, EGM handoff and artifacts. It is bound to that head,
configuration and risk digest. It cannot authorize a repaired candidate. This
local CLI records an operator attestation; it does not authenticate the person
named, enforce OS roles or replace GitHub branch protection. Agents must not
invent a human attestation or approve their own work. Holds block approval.
`verification_current` on AWAITING_HUMAN describes current technical evidence;
the state still means human review is outstanding.

## Bounded repair

Opt in before the initial run by adding this to the project configuration:

```json
"repair_policy": {
  "max_repairs": 2,
  "github": {"repository": "owner/repo", "workflow_ids": [12345678]}
}
```

The GitHub section is optional for local review repair. Use real workflow IDs
from the target repository. Never enable a broad workflow allowlist just to make
a failure eligible. Config changes invalidate existing verification, so configure
this before creating the candidate you intend to repair.

```bash
python factory.py repair --repo /path/to/project --ticket TICKET-001 \
  --head EXACT_CANDIDATE_SHA --source review
python factory.py repair --repo /path/to/project --ticket TICKET-001 \
  --head EXACT_CANDIDATE_SHA --source review --execute
# Or use a completed failed allowlisted GitHub Actions run:
python factory.py repair --repo /path/to/project --ticket TICKET-001 \
  --head EXACT_CANDIDATE_SHA --source github --run-id 123456789 --execute
```

Each explicit invocation performs **one** fresh repair attempt, then stops for
inspection (the opt-in exception is [automatic repair of routine findings](#automatic-repair-of-routine-findings)). Preview validates the source without consuming an attempt. A local
source must be a recorded CHANGES_REQUIRED review with nonempty findings and
unchanged raw review/test artifacts. Inconclusive verdicts, missing local tests
and pasted issue comments cannot supply repair authority.

For GitHub, the controller fetches authenticated API metadata using `gh api`,
checks the repository and head repository, exact candidate SHA, allowlisted
workflow ID, completed failure/timed-out conclusion, and push/pull_request event.
Fork runs and pull_request_target are rejected. Attempt-specific jobs must match
the same head/run/attempt. The run is fetched again to detect reruns during
collection. Evidence includes failed job/step names; full logs and annotations
are not downloaded. If these diagnostics are insufficient, the attempt may block
and needs operator investigation. The project owner is responsible for keeping
allowlisted workflows and their dependencies trusted.

The controller retains hashed source receipts and records a repair event before
execution. A given ticket/head can be consumed only once. It starts a fresh
worktree from the original base, provides the previous candidate and findings as
data, and reruns all checks, selected reviews and risk assessment. Failed or
interrupted attempts count; replacement tickets inherit history. `max_repairs`
limits total attempts to `1 + max_repairs`, also capped at three, so ordinary
retries consume the same budget. An explicit repair stops on failure, success or
human review. The only unattended repair is the automatic one below, under the same
budget, and nothing is ever published automatically. Holds and overlapping
reserved paths prevent repair. The retained prior worktree must still be clean.

A repaired candidate gets a new branch. An existing draft remains historical;
this version does not update/force-push it. Explicitly publish the newly reviewed
candidate and close the old draft through your normal process. No merge or
deployment is automatic.

## Automatic repair of routine findings

Off by default. Opt in by adding `auto` to `repair_policy`, then commit the
configuration:

```json
"repair_policy": {
  "max_repairs": 2,
  "auto": {"categories": ["lint", "imports", "test_naming", "formatting"]}
}
```

`categories` is a nonempty, duplicate-free list from those four names; no other key
is allowed. Without `auto`, `run` behaves as before and nothing is repaired without
a person.

### What counts as routine

A deterministic classifier in `repair.py` decides; no model is asked. A finding is
routine only when its **whole text** is a recognised mechanical form of an enabled
category: optionally a path and line, a tool name and a rule code, then a fixed
phrase, then at most a name, a location and a measurement. Containing a routine
word is not enough, and any added prose sends the finding to a person. A finding
given as an object is read from its `message` text. Another field may hold an
integer or null; a string is allowed only in `file`, `path`, `line`, `column`,
`rule`, `code`, `tool` or `severity`, and only as a single token. A final full stop
is ignored.

Accepted, with all four categories enabled:

| Finding | Category |
|---|---|
| `ruff F401: unused import os` | `imports` |
| `app.py:3: E501 line too long (101 > 100)` | `lint` |
| `trailing whitespace on line 3` | `formatting` |
| `black would reformat app.py` | `formatting` |
| `missing newline at end of file` | `formatting` |

Refused:

| Finding | Why it goes to a person |
|---|---|
| `unused import os, which changes behaviour` | Added prose, and `behaviour` and `changes` are judgement words. |
| `date formatting drops the timezone` | It mentions formatting but is not a mechanical form; it describes a behaviour. |
| `line too long in auth/login.py` | `auth` is a judgement word, even inside a path. |
| `unused variable csrf_token` | `csrf` and `token` are judgement words, even inside a name. |
| `Please remove the unused import os` | A sentence around the phrase. This is deliberately strict. |

### When a person is required

Any one of these is enough:

- `repair_policy.auto` is not set;
- the ticket's role is `critical`;
- the review verdict is not CHANGES_REQUIRED, or any lens is INCONCLUSIVE;
- a lens other than `standards` or `spec` (any specialist, such as security)
  raised CHANGES_REQUIRED;
- the assessed risk level is `high` or `critical`, or the risk assessor itself asked
  for a human (a level that is only in your `human_review_levels` does not block: the
  repaired candidate still waits at that gate);
- there are no findings, or more than 20;
- a finding is empty, longer than 1,000 characters or has more than 50 parts;
- a finding matches a judgement pattern (`HUMAN_REQUIRED`: security, auth, secrets,
  tokens, permissions, spec, acceptance, requirements, design, architecture, drift,
  migration, schema, behaviour, bugs, crashes, compatibility, coverage, missing
  tests, negations, effect words and similar). The words are also looked for inside
  names and paths: `_`, `-`, `/`, `.` and camelCase boundaries split them, so
  `user_password`, `isAuthenticated` and `api/user_permissions.py` go to a person;
- a finding is not a recognised mechanical form of an enabled category.

This list governs repair. A blocked review with no CHANGES_REQUIRED findings (for
example only INCONCLUSIVE) is an ordinary failure, which autopilot retries once per
distinct error.

The classifier is a filter on model output, not proof. What keeps an automatic
repair safe is that its candidate passes every check, review lens and risk gate
again.

### The repair itself

```bash
python factory.py repair --repo /path/to/project --ticket TICKET-001 \
  --head EXACT_CANDIDATE_SHA --source review --auto            # preview
python factory.py repair --repo /path/to/project --ticket TICKET-001 \
  --head EXACT_CANDIDATE_SHA --source review --auto --execute
```

`--auto` accepts only recorded review findings and refuses anything the classifier
refuses, before an attempt is used. It shares the attempt budget, the receipt and
the one-repair-per-candidate claim with a manual repair; the receipt and repair
event record `mode: auto` and the categories. Three things differ:

- the new worktree (same base) starts from the prior candidate's tree;
- the builder is told to correct only the listed findings and to change no
  behaviour or test assertion; the findings stay in a fenced data block;
- `commands.builder_routine` is used when configured.

`run --execute` does this itself. After the run, each ticket **that run built** and
left BLOCKED with a recorded review is repaired until it passes, a repair is
refused, the same findings remain (compared after removing hashes, paths and
numbers) or the attempt budget is spent. Tickets blocked by earlier runs are not
touched. Each time it refuses a repair it records an `auto_repair_skipped` event
with the reason: the classifier's, or a guard such as a hold, an overlapping
reserved path, the same findings remaining or an exhausted budget. When a repaired
candidate fails a check instead, the loop stops without that event; the ticket's
error says why. `run`'s outcomes and exit code reflect the state after repairs.
`run --execute --no-auto-repair` skips this step.

[Autopilot](AUTOPILOT.md) passes `--no-auto-repair` and schedules each
`repair --auto` as its own counted step. Unlike `run`, it also considers tickets
blocked before `auto` was enabled. Without `repair_policy`, autopilot no longer
retries a ticket blocked by review findings: it lists it in the inbox with
`factory.py retry --ticket T` for you to run.

A check failure that produces no review is not classified; it blocks as before. An
automatically repaired candidate is never approved by `approval_policy` and never
published automatically.

## Live ledger view

```bash
python factory.py events --repo /path/to/project --after 0 --limit 100
python factory.py events --repo /path/to/project --after 0 --follow
python factory.py dashboard --repo /path/to/project --port 8765
```

Open `http://127.0.0.1:8765`. The dashboard shows tickets, candidate SHAs, attempts,
recorded risk/approval, holds and an event stream. The attempt denominator is the current configured limit; `?` means configuration is unavailable. Search by ticket, state or title.
It polls every two seconds and retains the latest 1,000 events in the browser.
Links at the top switch to the console's other pages (Factory Floor, Assembly Line, Human Gate,
Agents & Sandboxes, Ledger & Audit) at `http://127.0.0.1:3100`, so start the console
([CONTROL_PLANE.md](CONTROL_PLANE.md)) for those links to load. Settings opens the dashboard's own `/settings` page.
The API returns consistent read-only SQLite snapshots with monotonically ordered
cursors and up to 500 events per page. Follow the returned cursor/has_more fields
to avoid skipping events. Ticket inventory is returned in full; very large ledgers
may need future server-side ticket pagination.

No config or valid provider login is needed to read the ledger. Missing ledgers
are never created by reads. The server binds only to loopback, requires local
Host/same-origin requests, serves local assets with a restrictive content policy,
and exposes no mutation endpoints. Ticket text renders as text, not HTML. Run it
under the local operator account; it is not a remotely authenticated dashboard.
States are recorded history, not a live certificate of filesystem/remote CI
validity. `status` and `publish` perform the current evidence checks. Ctrl-C stops
the viewer.

## Verification commands

Run `python -m unittest discover -s tests -v` from the toolkit root for the
stdlib integration suite. An optional real-browser check is available when
Playwright and Chromium are installed:

```bash
python tests/browser_smoke.py --browser /usr/bin/chromium --artifacts /tmp/factory-browser
```

It uses a temporary fixture ledger and loopback server, checks safe text,
filtering, live hold/event updates, reconnect behavior and mobile layout, and
optionally saves screenshots. It does not invoke providers or GitHub.
