# ADR 004: The factory never merges; a person does

**Status:** Accepted · **Recorded:** 2026-12-25

## Context

The factory produces code with AI agents and checks it automatically, but checks and AI
reviews can still be wrong. A merge into the main branch changes what everyone builds on, and
is hard to undo cleanly once others build on it.

## Decision

- The factory never merges into a real repository. (The sample-app demo script merges inside
  its own throwaway repository, as the owner would.) `publish` pushes a verified candidate and opens a **draft** pull
  request that says the verification was local and that a person must review and merge.
  Automatic merge is never enabled.
- A candidate the risk policy flags waits in the Human Gate. A person's approval
  (`factory.py approve`) is bound to the exact head commit, the risk evidence digest and the
  configuration hash. Any change to the candidate or configuration invalidates it.
- A standing approval policy, written by a named person in the committed configuration, may
  sign off routine risk gates. It can approve at most medium risk, and never a critical-role
  ticket, a repaired candidate, protected or excluded paths, a candidate whose risk assessor
  asked for a person, or work a scripted fixture reviewed or assessed.
- Before publishing, the factory re-verifies every review, check and approval artifact.

## Consequences

- Throughput is limited by human review. That is intended.
- The operator console is read-only: its approve, reject and escalate actions produce commands
  for a person to run, and the console never executes them.

## Alternatives considered

- **Auto-merge after green checks and reviews:** faster, but leaves no person accountable for
  what reaches the main branch.
