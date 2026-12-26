# ADR 009: The factory's modules live in `src/code_factory/`, with forwarders at the old names

**Status:** Accepted · **Recorded:** 2026-12-26

## Context

After the in-place splits (ADR 006), the checkout root still held 41 Python modules and five
packages beside the docs, the console, the skills and the scripts. The architecture review of
23 December 2026 recommended a `src/` package. The 22 December audit had declined that move
because it would break `python factory.py`, the scripts, every doc path and the checksums.
Users' configurations also hold absolute paths to `agent_bridge.py` and `test_report.py`, and
the factory pins those files in its toolchain identity.

## Decision

- Move every module and package unchanged (apart from its imports) to `src/code_factory/`.
  Inside the package, modules import each other as `code_factory.<name>`. The package imports
  without the checkout root on `sys.path`.
- Keep a three-line forwarder under each former name in the root (`factory.py`, `records.py`,
  `api/__init__.py`, ...), built on `_moved.py`:
  - imported, the old name is the same module object as the new one (`import records` and
    `from code_factory import records` share state, and a patch on either reaches both);
  - run as a script, it runs the moved module as `__main__`, as the old file ran.
- Keep handing out the root names: `configure.py` writes the root `agent_bridge.py` into
  configurations, the bridge starts the root `memory_mcp.py` and `skill_mcp.py`, and autopilot
  runs the root `factory.py`. `skills/` and `web/` stay in the root (`code_factory.HOME`).
- Pin the code that really runs: when `evidence.toolchain_identity` pins an absolute script
  that is a forwarder (the root `agent_bridge.py`, `test_report.py`, ...), it also pins the moved
  module, the package's `__init__.py` and `_moved.py`. The bridge's providers and the MCP servers
  it starts are pinned at their moved paths and their root names. Editing any of them still
  revokes verification.
- Leave the tests on the old names, so the existing suite checks compatibility. Tests that read
  source text read it from `src/code_factory/`. `tests/test_moved_names.py` checks every
  forwarder, the module identity, the scripts and the paths the factory hands out.

## Consequences

- The root lists documents, the console, skills, scripts and short forwarders. Code is in one
  package that tools and editors can treat as such.
- Every documented command, configured path and import keeps working. A configuration that
  pinned the old bridge files gets a new toolchain identity once. Candidates verified before the
  upgrade then fail the evidence check at publish or approval: publish or approve READY
  candidates before upgrading, or verify them again after.
- Two import paths exist until the forwarders are removed. New code uses `code_factory.<name>`.
- Running a moved file directly (`python src/code_factory/factory.py`) is not supported, and
  `module.__file__` now names the moved file. Run the root names.

## Alternatives considered

- **Move without forwarders:** breaks every configuration, doc command and script at once.
- **Forwarders that re-export names (`from code_factory.records import *`):** a second module
  object, so patches and shared state (`STOP`, the locks) would split.
- **A `pyproject.toml` with console scripts:** useful later, but it changes how the factory is
  installed, which is a separate decision.
