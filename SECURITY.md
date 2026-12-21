# Security policy

## Supported versions

Only the latest commit on `main` (currently the 0.5.x line) receives security fixes.
Older tags and release archives are not patched; upgrade to `main`.

## Reporting a vulnerability

**Do not open a public issue, pull request or discussion for a vulnerability.**

Report it privately through GitHub: open the repository's **Security** tab and choose
**Report a vulnerability**
(<https://github.com/ManishPandey21/Code-factory/security/advisories/new>). Include:

- what an attacker can do, and what they must already control (a ticket, a builder's
  output, a repository file, the local account);
- the commit you tested, your OS and Python version;
- the smallest steps or test that reproduce it.

This project has a single maintainer and fixes are best effort. You should get an
acknowledgement within 7 days. Please allow 90 days, or until a fix is released if that is
sooner, before you disclose publicly. Reporters are credited in the advisory unless they ask
not to be.

## What counts

The factory's safety claims are listed in the README's
[Safety boundary](README.md#safety-boundary) and in [docs/AUDIT.md](docs/AUDIT.md). Reports
that break one of them are in scope, for example:

- ticket, issue, memory or builder text that escapes its nonce-fenced data block
  (`fence.py`) and is followed as instructions;
- a candidate reaching READY, a draft PR or `policy-approve` without the cold-clone checks,
  negative controls, independent reviews or committed configuration the gates require;
- ledger tampering that `ledger-verify` does not detect;
- a path that escapes the repository or worktree despite `path_safety.py`;
- credentials, tokens or private repository content written to logs, evidence, prompts
  or the console API;
- the local console API (`control_plane_api.py`) or console (`control-plane/`) being reachable
  or exploitable from another origin or host.

## Known limits (not vulnerabilities)

These are documented and are not treated as vulnerabilities on their own:

- the factory is **not production-certified**; agent code runs as your own account and
  local worktrees are not a sandbox;
- deterministic test fixtures (`tests/fake_agent.py`, `tests/assurance_agent.py`,
  `examples/sample-app/scripted_agent.py`) do not evaluate model behavior;
- weaknesses that need an attacker who already controls the local account or the
  factory home directory.

## Automated checks

CodeQL (`.github/workflows/codeql.yml`), dependency review on pull requests
(`.github/workflows/dependency-review.yml`) and Dependabot version updates
(`.github/dependabot.yml`) run in CI. Repository-level settings (private vulnerability
reporting, secret scanning, Dependabot alerts) are listed in
[docs/REPOSITORY_SETTINGS.md](docs/REPOSITORY_SETTINGS.md).
