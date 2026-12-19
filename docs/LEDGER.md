# Ledger verification

Every state change is an event in the local SQLite ledger, and every event is
hash-chained: each stores the previous event's hash and its own (SHA-256 over the
previous hash, sequence, ticket, state, time and payload), written in the same
transaction. An edited, deleted or inserted event breaks the chain.

## Verify

```bash
python factory.py ledger-verify --repo PATH
```

It recomputes the whole chain and prints the status, event counts and the chain
**head** as `sequence` and `hash`. It exits 1 and names the problem if the chain
is broken.

| Status | Meaning |
|---|---|
| `sealed` | The chain verifies. |
| `empty` | No events yet. |
| `unsealed` | A ledger from before the chain that has not been written since. Edits are not yet detectable; the next recorded event seals it. Deleting the chain table also looks like this, so do not treat it as passing. |
| `broken` | The chain fails, including a chain table that exists but was emptied. |

## Pin the head outside the ledger

The chain lives in the file it protects, so someone who can write that file could
rewrite every hash or cut off the newest events. To catch that, save the head as
`SEQUENCE:HASH` somewhere else (a commit message, a ticket comment, a notes file)
and check it later:

```bash
python factory.py ledger-verify --repo PATH --expect SEQUENCE:HASH
```

It fails if the saved head no longer matches or lies past the current head.

`publish` does this for you: each draft PR it creates carries the chain head and
this command, and publishing is refused while the chain is broken.

## More

- The Control Plane's ledger page shows the same checks plus sequence, timestamp
  and state consistency: [Control Plane: ledger and audit](CONTROL_PLANE.md).
- Read-only event feed and dashboard: [assurance and operations](ASSURANCE_OPERATIONS.md#live-ledger-view).
