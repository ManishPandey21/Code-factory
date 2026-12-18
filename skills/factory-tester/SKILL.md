---
name: factory-tester
description: Tester for Infra Code Factory. Loaded by the factory into builder runs so the tests a builder writes pass the controller's verification; also guides a coordinator designing checks and negative controls.
disable-model-invocation: true
---

# Tester

The controller is the tester of record: it reruns every check in a cold checkout,
reads named JUnit results, and then plants a known defect (the negative control) to
prove the tests can fail. These rules make your tests count as evidence.

## Tests the controller accepts

- **New files only.** Put new tests in new files listed in the ticket's paths.
  Editing or deleting an existing test or snapshot rejects the attempt.
- **One behaviour per test, named for it** (`test_save10_rounds_half_up`). Reviewers
  map each acceptance criterion to test IDs, so names must say what they prove.
- **Fail by assertion.** A test must fail with an assertion error when the
  behaviour breaks, not with an import error, crash or timeout. Collection errors and
  skipped tests block verification.
- **Deterministic.** No network, real clock, randomness without a seed, sleeps, test
  ordering dependencies or files outside a temporary directory.
- **Check expected values by hand.** Work out each expected value from the rule in
  the ticket before writing it down; rounding, boundaries and time zones are where
  wrong expectations hide. Run the test and read the failure before trusting it.
- **Exercise the public path.** At least one test per criterion goes through the
  public API or UI the ticket names, so the integration checks see it.
- **Cover edges the ticket names:** invalid input, empty input, boundaries, error
  messages and the unchanged behaviour of existing callers.

## How the controller judges a candidate

1. Every configured check passes in a fresh clone, with at least `min_tests` tests.
2. The planted defect makes every declared test fail. Your new tests may also fail
   under that defect: that is extra coverage, recorded as `new_tests_caught`. A test
   that existed before your change must not start failing.
3. Reviewers confirm each acceptance criterion maps to an observed test ID.

## For the coordinator: designing checks

Each check names a domain, a kind (unit, api, integration, ...), a trusted runner,
a report path, a minimum test count and a negative control: a command that plants a
real defect in production code and the exact test IDs it must break. Keep runners
outside the repository and let them choose the test folders. Full rules:
`../../docs/NAMED_EVIDENCE.md`.
