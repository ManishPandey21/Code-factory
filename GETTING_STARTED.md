# Getting started

The shortest path from nothing to a reviewed draft PR on your own project:
**install → configure → first ticket → publish**. Each step lists only what is
required; links point to the reference pages for everything else.

Want to see it work first? Run the [5-minute quick experience](README.md#5-minute-quick-experience)
(no credentials, about 15 seconds), then come back here.

Throughout, `FACTORY` is where you put this toolkit and `PROJECT` is your
application repository. Use absolute paths. On Windows use `python` and paths
such as `C:/Tools/infra-code-factory`.

## 1. Install

You need:

| Tool | Why | Check |
|---|---|---|
| Python 3.10+ | runs the toolkit (no pip dependencies) | `python --version` |
| Git 2.29+ | worktrees and cold checkouts | `git --version` |
| Claude Code and/or Codex CLI, logged in | builders and reviewers | `claude --version`, `codex --version` |
| GitHub CLI (`gh`), logged in, and push access | publishing drafts, CI repair | `gh auth status` |

Put the toolkit in a stable directory **outside** your application repository,
then confirm it works on your machine:

```bash
git clone https://github.com/ManishPandey21/Code-factory.git FACTORY
```

```bash
python FACTORY/examples/quickstart.py
```

Log in to each CLI through its normal flow. Never put credentials in tickets or config.

## 2. Configure

Work on a clean setup branch of `PROJECT`. The factory never stashes, resets or
cleans your work, and it refuses to run on a dirty base.

**2a. Initialize** (preview, then apply). This creates `.infra-factory/config.json`
and keeps any existing config.

```bash
python FACTORY/factory.py init --repo PROJECT
```

```bash
python FACTORY/factory.py init --repo PROJECT --apply
```

**2b. Map agents to models** (preview, then apply). Pass your installed
Superpowers `test-driven-development/SKILL.md` and a model ID your account can use.
Use `--provider claude` for Claude. If your project has no `checks` yet, add
`--builder-command "python -m pytest"` (or your runner) so builders can run tests.

```bash
python FACTORY/configure.py --repo PROJECT --tdd-skill /path/to/test-driven-development/SKILL.md --provider codex --model YOUR_MODEL_ID
```

```bash
python FACTORY/configure.py --repo PROJECT --tdd-skill /path/to/test-driven-development/SKILL.md --provider codex --model YOUR_MODEL_ID --apply
```

**2c. Edit `.infra-factory/config.json`.** Set three things; empty or placeholder
values block every run on purpose:

- `base_ref`: your integration branch (`init` writes `main`).
- `checks`: the project's real non-interactive build, lint and typecheck commands,
  as argv arrays run from the repository root (no shell). Example shape only:

  ```json
  "checks": [["python", "-m", "pytest", "-q"], ["npm", "run", "build"]]
  ```

  Only list tools your project uses. Use a wrapper script for monorepo
  subdirectories or multi-step checks, never watch mode or fixed shared ports. On
  Windows, check how `.cmd` tools resolve without a shell.

- `verification`: test suites with named reports and a deliberate-defect control.
  Start from [examples/verification-policy.json](examples/verification-policy.json)
  and replace every `/ABS/...` path and `REPLACE_*` test ID. How it works:
  [Named evidence](docs/NAMED_EVIDENCE.md); full setup rules:
  [Hardening setup](docs/HARDENING_SETUP.md).

Also add `.factory-test-output/` to `.gitignore`.

**2d. Commit the setup** to `base_ref` through your normal review, and remove the
config backup `configure.py` made. The base checkout must be clean at `base_ref`.
This step is required: `run`, `approve`, `publish`, `repair`, `policy-approve`,
`reconcile`, `refresh` and `autopilot` refuse to execute (exit 2, "Configuration is not committed") until
`.infra-factory/config.json` is committed and unchanged, so an unreviewed config can
never build, approve, repair or publish work. `plan`, `intake` and `link-issue` only
create or link tickets and are not gated; nothing they produce runs without a gated
`run`. Before you commit, `init`, `status`, `inbox` and the `run` and `reconcile` previews work;
previews of an existing candidate (`publish`, `repair`, `policy-approve`) are refused
until the configuration is committed.

## 3. First ticket

A ticket is a JSON file: what to build, how to accept it, and which paths it may
touch. Copy [examples/DEMO-001.json](examples/DEMO-001.json) and edit it. The
fields are described in the [ticket schema](docs/TICKET_SCHEMA.md). Keep ticket
files outside the checkout, or commit them first.

```bash
python FACTORY/factory.py add --repo PROJECT --ticket /path/to/tickets/001.json
```

Preview, then run. The preview lists what would run and, under `waiting`, why
anything else would not (dependencies, overlapping paths).

```bash
python FACTORY/factory.py run --repo PROJECT
```

```bash
python FACTORY/factory.py run --repo PROJECT --execute
```

A builder works in its own worktree beside `PROJECT`. The checks then run in a
fresh cold clone, a negative control confirms the tests catch a deliberate defect,
and two independent reviewers check the exact candidate. Then look at the result:

```bash
python FACTORY/factory.py status --repo PROJECT
```

`READY` means all of that passed. `BLOCKED` gives the reason in `error`: fix the
cause, then `retry` (see [recovery](docs/RECOVERY.md)). Up to two independent
tickets run together by default (`--limit`, capped by `max_parallel`).

## 4. Publish

Inspect the READY ticket's checks, both reviews and its diff (the worktree path
is in `status`). Preview, then publish a **draft** PR:

```bash
python FACTORY/factory.py publish --repo PROJECT --ticket TICKET-001
```

```bash
python FACTORY/factory.py publish --repo PROJECT --ticket TICKET-001 --execute
```

Publish re-checks the candidate, config, base, reviews, recorded evidence and the
ledger chain before it pushes. It never merges. A network or auth failure leaves
the ticket READY with an `error` note, so fix it and run `publish` again. Wait for
remote CI, then merge as a person.

## Next

- Let the factory drive tickets for you: [autopilot](docs/AUTOPILOT.md).
- Drive it from a coordinator session: [coordinator prompt](docs/COORDINATOR.md).
- Everything else: [documentation index](docs/README.md).

Before relying on it beyond a local pilot, read [AUDIT.md](docs/AUDIT.md#production-release-blockers-and-required-acceptance).
Local checks do not replace isolated identities, signed verification and branch protection.
