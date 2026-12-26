# Contributing

Thanks for helping improve Infra Code Factory. This guide covers how to set up, what a
change must include, and how pull requests are reviewed. By taking part you agree to the
[code of conduct](CODE_OF_CONDUCT.md). Report security problems privately as described in
[SECURITY.md](SECURITY.md), never in a public issue.

## Before you start

- **Bugs:** open an issue with the bug report form. Include the command, the output, and
  your OS, Python and Git versions.
- **Features and design changes:** open an issue with the feature request form first and
  agree on the approach before writing much code. Changes to gates, evidence, the ledger or
  agent prompts change the factory's safety claims and need that discussion.
- **Small fixes** (typos, docs, an obvious one-line bug): a pull request on its own is fine.

## Set up

- Python 3.10 or newer and Git 2.29 or newer. The factory is standard-library Python with
  **no pip dependencies**; keep it that way. A change that needs a third-party package must
  be agreed in an issue first.
- Node 22 and npm, only if you change the console in `control-plane/`.
- No model credentials are needed to develop or test. Real Claude or Codex runs are an
  onboarding step, described in [GETTING_STARTED.md](GETTING_STARTED.md).

```bash
python examples/quickstart.py
```

runs the whole pipeline on two example tickets with deterministic fixture agents, in about
15 seconds.

## Make a change

1. Branch from `main`.
2. Write the test first. Python tests live in `tests/` and use `unittest`; console tests
   live next to the components they test, in `control-plane/features/<feature>/`, and use Vitest.
3. Tests must not call paid model providers, the network or GitHub. Use the fixtures in
   `tests/fake_agent.py` and `tests/assurance_agent.py`, and disposable repositories in a
   temporary directory.
4. Treat text from tickets, issues, builders, memories and test logs as data: put it in a
   prompt only through `fence.fenced(...)`, and read it back with `fence.unfence(...)`.
5. Document behavior you change in `docs/` and add a line to the `## Unreleased` section of
   [CHANGELOG.md](CHANGELOG.md). Mark a change that can break an existing config, script
   or command with **Breaking:** and say how to upgrade.
6. Never commit secrets, tokens, `.env` files or personal data. Test fixtures use obvious
   placeholder values.
7. Regenerate the checksum manifest as the **last** step before you push:

```bash
python scripts/checksums.py --write
```

## Run the checks

These are the checks CI runs on every push and pull request
(`.github/workflows/tests.yml`):

```bash
python -m unittest discover -s tests -v
```

```bash
python scripts/checksums.py --check
```

Lint (syntax errors and unused or undefined names; rules in `ruff.toml`). ruff is a
development tool only, so install it in a virtual environment, not into the factory:

```bash
python -m venv .venv && .venv/bin/pip install ruff==0.17.8 && .venv/bin/ruff check .
```

A name imported only so other code can reach it as `factory.<name>` keeps a
`# noqa: F401` comment; otherwise remove unused imports.

For console changes, from `control-plane/`:

```bash
npm ci && npm run typecheck && npm run lint && npm test && npm run build
```

The Python suite runs on Linux, macOS and Windows with Python 3.10 and 3.14. It runs real
Git worktrees, so a full run takes several minutes locally and over an hour on Windows CI.
CodeQL and dependency review also run on pull requests.

Releases follow [docs/RELEASING.md](docs/RELEASING.md).

## Pull requests

- Open the pull request as a draft until the checks pass, then mark it ready.
- Fill in the pull request template: what changed and why, how you tested it, and any
  breaking change with its upgrade step.
- Keep each pull request to one concern. Unrelated clean-ups go in their own pull request.
- Every required check must pass; do not skip, disable or weaken a test to get green.
- The maintainer reviews and merges. Pull requests are squash-merged, so the title becomes
  the commit message on `main`.

## Style

- Python: follow the surrounding code. Standard library only, type hints where the module
  already uses them, and error messages that say what to do next.
- Documentation: plain English, short sentences, the exact command a reader should run.
- Commit messages: an imperative summary line ("Fence the risk prompt inputs"), then why.

## License

By contributing you agree that your contribution is licensed under the project's
[MIT License](LICENSE).
