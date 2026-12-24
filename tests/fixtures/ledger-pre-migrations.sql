BEGIN TRANSACTION;
CREATE TABLE assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT, goal_id TEXT, ticket_id TEXT NOT NULL, head_sha TEXT NOT NULL,
    kind TEXT NOT NULL, name TEXT NOT NULL, path TEXT, source TEXT NOT NULL, status TEXT NOT NULL,
    evidence_sha256 TEXT, at REAL NOT NULL);
CREATE TABLE event_chain (sequence INTEGER PRIMARY KEY, prev_hash TEXT NOT NULL, hash TEXT NOT NULL, sealed_at REAL NOT NULL, backfilled INTEGER NOT NULL DEFAULT 0);
INSERT INTO "event_chain" VALUES(1,'0000000000000000000000000000000000000000000000000000000000000000','9ab8e204a17cc9ed40bb76e993b770c6cdcaa6be0bcd06fe43aafd21cfda9b1c',1798136071.4612579,0);
INSERT INTO "event_chain" VALUES(2,'9ab8e204a17cc9ed40bb76e993b770c6cdcaa6be0bcd06fe43aafd21cfda9b1c','f057d76f6fdf33527206e178523ec4973fa9edd8660440534cc83509feedf436',1798136071.5800808,0);
INSERT INTO "event_chain" VALUES(3,'f057d76f6fdf33527206e178523ec4973fa9edd8660440534cc83509feedf436','9167c029191e220467d3394ee9646cf2081d316e03cbe50864930aa7cf089fd5',1798136071.6985543,0);
CREATE TABLE events (sequence INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT NOT NULL, state TEXT NOT NULL, at REAL NOT NULL, details TEXT NOT NULL);
INSERT INTO "events" VALUES(1,'DEMO-001','PENDING',1798136071.4612064,'{"action": "add", "inherited_attempts": 0, "supersedes": []}');
INSERT INTO "events" VALUES(2,'DEMO-001','PENDING',1798136071.5800014,'{"action": "hold", "hold_reason": "fixture hold", "hold_version": 1, "reason": "fixture hold"}');
INSERT INTO "events" VALUES(3,'DEMO-001','PENDING',1798136071.6984773,'{"action": "release", "hold_reason": null, "hold_version": 2, "reason": "fixture release"}');
CREATE TABLE exploration (
    id INTEGER PRIMARY KEY AUTOINCREMENT, goal_id TEXT, ticket_id TEXT NOT NULL, attempt INTEGER NOT NULL,
    head_sha TEXT, outcome TEXT NOT NULL, verdict TEXT, fingerprint TEXT NOT NULL, summary TEXT NOT NULL,
    evidence_sha256 TEXT, at REAL NOT NULL);
CREATE TABLE goals (
            id TEXT PRIMARY KEY, goal_json TEXT NOT NULL, state TEXT NOT NULL,
            planner_runs INTEGER NOT NULL DEFAULT 0, last_digest TEXT,
            created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE proposals (
    id TEXT PRIMARY KEY, goal_id TEXT NOT NULL, run INTEGER NOT NULL, ticket_json TEXT NOT NULL,
    rationale TEXT NOT NULL, derived_from TEXT NOT NULL, state TEXT NOT NULL, reason TEXT,
    decided_by TEXT, note TEXT, created REAL NOT NULL, decided REAL);
CREATE TABLE ticket_controls (
        ticket_id TEXT PRIMARY KEY, reason TEXT, version INTEGER NOT NULL);
INSERT INTO "ticket_controls" VALUES('DEMO-001',NULL,2);
CREATE TABLE tickets (
            id TEXT PRIMARY KEY, ticket TEXT NOT NULL, state TEXT NOT NULL,
            branch TEXT, worktree TEXT, base_sha TEXT, head_sha TEXT,
            review_json TEXT, error TEXT, owner_pid INTEGER, owner_host TEXT,
            updated REAL NOT NULL, config_hash TEXT, checks_json TEXT, pr_url TEXT, handoff_json TEXT, attempts INTEGER NOT NULL DEFAULT 0);
INSERT INTO "tickets" VALUES('DEMO-001','{"id": "DEMO-001", "title": "Add a greeting function with behavior tests", "description": "Implement greeting(name) in greeting.py. Strip surrounding whitespace, return Hello, <name>!, and reject blank names with ValueError. Add focused unittest tests in test_greeting.py. Do not edit any other files.", "acceptance": ["greeting('' Manish '') returns ''Hello, Manish!''", "A blank name raises ValueError", "Tests fail for the intended behavior before implementation and pass afterward"], "paths": ["greeting.py", "test_greeting.py"], "depends_on": [], "role": "backend", "spec": {"ui": {"not_applicable": "This example adds no UI."}, "api": {"impact": "Public Python function interface described above", "acceptance": ["greeting('' Manish '') returns ''Hello, Manish!''"]}, "data": {"not_applicable": "No persisted data or schema changes."}, "cross_cutting": {"impact": "Input validation and reproducible regression tests", "acceptance": ["No network or external side effects"]}}}','PENDING',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,1798136071.4611287,NULL,NULL,NULL,NULL,0);
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('events',3);
COMMIT;
