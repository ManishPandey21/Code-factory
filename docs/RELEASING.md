# Releasing

How a version of Infra Code Factory is cut. The factory has no package to publish: a release
is a commit on `main`, an annotated tag and a GitHub release whose notes are the CHANGELOG
section. `tests/test_versioning.py` keeps the README title and the CHANGELOG in step.

## Version numbers

Versions are `MAJOR.MINOR.PATCH` ([semantic versioning](https://semver.org/)). While the
version is below 1.0:

- a release with any **Breaking:** entry, or a new command or workflow, raises MINOR
  (0.5.x to 0.6.0);
- a release with only fixes and documentation raises PATCH (0.6.0 to 0.6.1).

`control-plane/package.json` keeps its own version (`0.1.0`). The console is a private
package that ships inside this repository, so it is not released or tagged separately.

## CHANGELOG layout

`CHANGELOG.md` starts with `# Changelog`, then `## Unreleased`, then one
`## X.Y.Z — title` section per release, newest first. Every change adds a line under
`## Unreleased` in the same pull request.

## Cut a release

1. On a branch from `main`, rename `## Unreleased` to `## X.Y.Z — <one-line title>`, and add
   a new empty `## Unreleased` above it.
2. Change the version in the README's first line to `X.Y.Z`.
3. Add `docs/VALIDATION_VX.Y.Z.md` (copy the layout of `docs/VALIDATION_V050.md`) with the
   CI run of the release commit, and point `docs/VALIDATION_CURRENT.md` at it.
4. Run `python scripts/checksums.py --write` last, then open a pull request. Merge it once
   every required check passes.
5. The maintainer tags the merge commit and publishes the release. Write the `X.Y.Z`
   section of the CHANGELOG to `notes.md`, then:

```bash
git tag -a vX.Y.Z -m "Infra Code Factory X.Y.Z" && git push origin vX.Y.Z
```

```bash
gh release create vX.Y.Z --title "Infra Code Factory X.Y.Z" --notes-file notes.md
```

State each **Breaking:** entry and its upgrade step at the top of the release notes.
