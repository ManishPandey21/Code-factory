# Sample app: a tip calculator built by the factory

A small but real app, built ticket by ticket through the whole pipeline:
`tipcalc`, which splits a bill plus tip evenly, in exact decimal money.

```bash
python scripts/sample_app_pilot.py --agents scripted      # no model, about 30 seconds
python scripts/sample_app_pilot.py --agents claude --model claude-sonnet-5-5 \
    --tdd-skill /path/to/superpowers/skills/test-driven-development/SKILL.md
```

The pilot creates a throwaway application repository, commits a factory
configuration for it, and drives two dependent tickets:

| Ticket | Builds | Paths |
|---|---|---|
| [TIP-001](tickets/TIP-001.json) | `split_bill(total, tip_percent, people)`: tip, half-up cent rounding, validation | `tipcalc/__init__.py`, `tipcalc/core.py`, `tests/test_core.py` |
| [TIP-002](tickets/TIP-002.json) | `python -m tipcalc TOTAL TIP_PERCENT PEOPLE` (depends on TIP-001) | `tipcalc/cli.py`, `tipcalc/__main__.py`, `tests/test_cli.py` |

Each ticket is built in its own worktree, checked in a cold clone, attacked by
three deliberate defects, reviewed by both lenses and, once READY, merged into
`main` locally so the next ticket builds on it. The pilot treats every human gate
as pre-approved: if the risk assessor holds a candidate in AWAITING_HUMAN it runs
`approve` as the owner. Nothing is pushed; `publish` is previewed only. At the end
it runs the finished app from `main` and verifies the ledger.

## What the factory checks

Everything under [trusted/](trusted/) is operator-owned and lives outside the app
repository, so builders can neither see nor edit it:

- [run_suite.py](trusted/run_suite.py) writes one JUnit report: a sanity case, the
  operator's [acceptance tests](trusted/acceptance.py) for each module that exists,
  and one case per builder test file (`repo/tests/test_core.py`).
- [mutate.py](trusted/mutate.py) injects a defect into `tipcalc/core.py` by wrapping
  `split_bill`, whatever the builder's implementation looks like.

The three required backend checks each inject a different defect and name the tests
that must fail. The builder's own `tests/test_core.py` is always among them, so a
builder whose tests miss one of these defects is blocked, not just one whose code
is wrong:

| Check | Defect | Must fail |
|---|---|---|
| `backend-unit` | every share one cent too high | even split, rounding, `tests/test_core.py` |
| `backend-api` | invalid input returns 0.00 instead of raising | validation, `tests/test_core.py` |
| `backend-integration` | the tip is ignored | even split, `tests/test_core.py` |

`--agents scripted` uses [scripted_agent.py](scripted_agent.py), which writes a
known-good reference solution and is never presented as a model run. It runs through the
bridge's [scripted provider](../../docs/PROVIDERS.md#the-scripted-provider), which records each
run with no model and no token usage. The pilot sets `"scripted_reviews": true` and prints
which reviews a fixture produced.
`tests/test_sample_app.py` runs it, and also checks that a builder whose tests skip
validation (`SAMPLE_APP_WEAK_TESTS=1`) is blocked by the `backend-api` control.

With real agents you need Python 3.10+, a signed-in Claude Code (or Codex) CLI and
the Superpowers TDD skill. Reviewers run in a fresh, empty profile and only see a login stored in
`~/.claude/.credentials.json` or passed as `CLAUDE_CODE_OAUTH_TOKEN`. On macOS the
login lives in the Keychain, so run `claude setup-token` and
`export CLAUDE_CODE_OAUTH_TOKEN=...` in the same terminal first. The builder may run `python3 -m unittest` and read-only
git. Expect a few minutes and a few agent runs per ticket.
