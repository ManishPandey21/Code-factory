## Summary

<!-- What changes and why. Link the issue: "Fixes #123". -->

## Changes

-

## Breaking changes and upgrade

<!-- "None", or what stops working and the exact upgrade step. Mark the CHANGELOG line with **Breaking:**. -->

None.

## Testing

- [ ] `python -m unittest discover -s tests -v` passes locally (say which OS and Python)
- [ ] New or changed behavior has a test that failed before the change
- [ ] Console changes: `npm run typecheck`, `npm test` and `npm run build` pass in `control-plane/`
- [ ] `python scripts/checksums.py --check` passes (regenerated with `--write` as the last step)

## Checklist

- [ ] `CHANGELOG.md` has a line under `## Unreleased`
- [ ] Docs in `docs/` describe the new behavior
- [ ] Untrusted text reaches prompts only through `fence.fenced(...)`
- [ ] No secrets, tokens or personal data in code, fixtures or logs
