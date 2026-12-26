# Sample app: a Rubik's cube solver built by the factory

A harder sample than the [tip calculator](../sample-app/README.md): `cubesolver`,
which models a 3x3x3 cube, parses move notation and solves any reachable cube in at
most 60 moves, with a command line on top.

```bash
python scripts/cube_solver_pilot.py --agents scripted      # no model, about 2 minutes
python scripts/cube_solver_pilot.py --agents claude --model claude-sonnet-5-6 \
    --tdd-skill /path/to/superpowers/skills/test-driven-development/SKILL.md
```

The pilot works like the tip-calculator one (it reuses `scripts/sample_app_pilot.py`):
a throwaway application repository, a committed factory configuration, two dependent
tickets, each built, cold-checked, attacked by three defects, reviewed by both lenses
and merged into `main` locally once READY. At the end it solves a 15-move scramble and
the superflip with `python -m cubesolver`, checks each solution with the app's own
cube model and verifies the ledger.

| Ticket | Builds | Paths |
|---|---|---|
| [CUBE-001](tickets/CUBE-001.json) | `Cube`, `parse_moves`, `invert` and `solve(cube)`: at most 60 moves, 30 s per solve | `cubesolver/__init__.py`, `cubesolver/cube.py`, `cubesolver/solver.py`, `tests/test_cube.py`, `tests/test_solver.py` |
| [CUBE-002](tickets/CUBE-002.json) | `python -m cubesolver "SCRAMBLE"` (depends on CUBE-001) | `cubesolver/cli.py`, `cubesolver/__main__.py`, `tests/test_cli.py` |

## What the factory checks

[trusted/](trusted/) is operator-owned and outside the app repository:

- [acceptance.py](trusted/acceptance.py) checks only the public API and facts true of
  any correct cube model: four quarter turns are the identity, `(R U)` has order 105,
  a scramble followed by its inverse is solved, and every solution, for single turns,
  three seeded 25-move scrambles and the superflip, is valid notation, at most 60
  moves, under 30 seconds and actually solves the cube.
- [run_suite.py](trusted/run_suite.py) writes one JUnit report (the tip calculator's
  runner with the package name changed).
- [mutate.py](trusted/mutate.py) wraps one public function in the builder's code:

| Check | Defect | Must fail |
|---|---|---|
| `backend-unit` | `solve()` drops its last move | single turn, superflip, random scrambles, `tests/test_solver.py` |
| `backend-api` | `parse_moves()` returns `[]` for bad notation | bad notation, `tests/test_cube.py` |
| `backend-integration` | `solve()` returns its moves reversed | superflip, random scrambles, `tests/test_solver.py` |

The engine is one ticket on purpose. The factory runs every check's negative control
on every backend ticket, and fails a control that breaks a test that already existed
on the base unless that test is declared. So every defect has to target code that
exists from the first ticket, and each declared list has to be exactly what breaks.
With the solver in a ticket of its own, the CLI ticket's base would hold solver
tests that the cube defects break, and they could not be declared for the first
ticket, where they don't exist yet.

`--agents scripted` uses [scripted_agent.py](scripted_agent.py), which copies the
reference solution in [reference/](reference/) (a Thistlethwaite four-phase solver,
about 30 to 35 moves, under a second per solve) and is never presented as a model
run. `tests/test_cube_solver.py` runs it, and checks that a builder whose solver tests
only cover the solved cube (`CUBE_WEAK_TESTS=1`) is blocked by the drop-last-move
control. With real agents you need what the tip-calculator pilot needs: Python 3.10+,
a signed-in Claude Code (or Codex) CLI and the Superpowers TDD skill.
