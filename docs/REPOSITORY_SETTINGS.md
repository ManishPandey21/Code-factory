# Repository settings

Settings only the repository owner can apply in GitHub. The factory never changes them.
They make the CI checks in `.github/workflows/tests.yml` binding on `main`.

## Settings for `main`

- Require a pull request before merging, with **0 required approvals** (a sole
  maintainer cannot approve their own PR).
- Require these status checks, exactly as GitHub displays them:
  - `test (ubuntu-latest, 3.10)`
  - `test (ubuntu-latest, 3.14)`
  - `test (macos-latest, 3.10)`
  - `test (macos-latest, 3.14)`
  - `test (windows-latest, 3.10)`
  - `test (windows-latest, 3.14)`
  - `console` (typecheck, lint, tests and build of `control-plane/`)
  - `lint` (`ruff check .` on the Python code)
  - `checksums` (`python scripts/checksums.py --check`)
- Block force pushes.
- Block deletion of the branch.

## Apply with `gh api`

This uses a repository ruleset rather than classic branch protection: rulesets are the
current mechanism, are versioned as one JSON object, and can be listed or edited later
with `gh api repos/ManishPandey21/Code-factory/rulesets`. Run it as the owner:

```
gh api --method POST repos/ManishPandey21/Code-factory/rulesets --input - <<'JSON'
{
  "name": "main",
  "target": "branch",
  "enforcement": "active",
  "conditions": {"ref_name": {"include": ["refs/heads/main"], "exclude": []}},
  "rules": [
    {"type": "deletion"},
    {"type": "non_fast_forward"},
    {"type": "pull_request", "parameters": {
      "required_approving_review_count": 0,
      "dismiss_stale_reviews_on_push": false,
      "require_code_owner_review": false,
      "require_last_push_approval": false,
      "required_review_thread_resolution": false}},
    {"type": "required_status_checks", "parameters": {
      "strict_required_status_checks_policy": false,
      "required_status_checks": [
        {"context": "test (ubuntu-latest, 3.10)"},
        {"context": "test (ubuntu-latest, 3.14)"},
        {"context": "test (macos-latest, 3.10)"},
        {"context": "test (macos-latest, 3.14)"},
        {"context": "test (windows-latest, 3.10)"},
        {"context": "test (windows-latest, 3.14)"},
        {"context": "console"},
        {"context": "lint"},
        {"context": "checksums"}
      ]}}
  ]
}
JSON
```

## Order

Apply the ruleset only after the CI run of the pull request that adds the `console`, `lint` and
`checksums` jobs has shown those job names. A required check that has never reported
cannot be satisfied and would block every merge.

## Security settings

The repository is public, so these are free. State on 21 Dec 2026, read with
`gh api repos/ManishPandey21/Code-factory`:

| Setting | State | Why |
|---|---|---|
| Secret scanning | on | Alerts on committed credentials. |
| Secret scanning push protection | on | Blocks a push that contains a known credential format. |
| Dependency graph | **off** | The `dependency-review` check needs it and fails with "Dependency review is not supported on this repository" until it is on. Dependabot alerts need it too. Turn it on in Settings → Code security. |
| Private vulnerability reporting | **off** | [SECURITY.md](../SECURITY.md) asks reporters to use it. Turn it on. |
| Dependabot alerts | unknown (needs owner access to read) | Alerts on vulnerable dependencies of the console. Turn it on. |
| Dependabot security updates | **off** | Opens pull requests that fix those alerts. Turn it on. |
| CodeQL default setup | not configured | Leave it off: `.github/workflows/codeql.yml` is the advanced setup, and GitHub refuses both at once. |

Turn on the dependency graph first, in Settings → Code security (Advanced Security), then apply the rest as the owner:

```
gh api --method PUT repos/ManishPandey21/Code-factory/private-vulnerability-reporting
```

```
gh api --method PUT repos/ManishPandey21/Code-factory/vulnerability-alerts
```

```
gh api --method PUT repos/ManishPandey21/Code-factory/automated-security-fixes
```

Version updates need no setting: `.github/dependabot.yml` enables them for GitHub Actions
and the console's npm packages.

The `CodeQL` and `Dependency review` workflows report the checks
`analyze (python)`, `analyze (javascript-typescript)` and `dependency-review`. They are not
in the ruleset above. Add them to `required_status_checks` only after they have reported on
a pull request (see Order), and only if a CodeQL alert or a vulnerable new dependency
should block a merge rather than be triaged.

## Keeping `SHA256SUMS` current

The `checksums` check fails whenever a tracked file changes without the manifest.
Regenerate with `python scripts/checksums.py --write` as the last change before each
push, and verify with `python scripts/checksums.py --check`.
