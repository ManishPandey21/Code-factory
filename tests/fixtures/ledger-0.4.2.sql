BEGIN TRANSACTION;
CREATE TABLE events (sequence INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT NOT NULL, state TEXT NOT NULL, at REAL NOT NULL, details TEXT NOT NULL);
INSERT INTO "events" VALUES(1,'DEMO-001','PENDING',1798136057.4597204,'{"action": "add", "inherited_attempts": 0, "supersedes": []}');
INSERT INTO "events" VALUES(2,'DEMO-001','PENDING',1798136057.5344524,'{"action": "hold", "hold_reason": "fixture hold", "hold_version": 1, "reason": "fixture hold"}');
INSERT INTO "events" VALUES(3,'DEMO-001','PENDING',1798136057.6152949,'{"action": "release", "hold_reason": null, "hold_version": 2, "reason": "fixture release"}');
CREATE TABLE ticket_controls (
        ticket_id TEXT PRIMARY KEY, reason TEXT, version INTEGER NOT NULL);
INSERT INTO "ticket_controls" VALUES('DEMO-001',NULL,2);
CREATE TABLE tickets (
            id TEXT PRIMARY KEY, ticket TEXT NOT NULL, state TEXT NOT NULL,
            branch TEXT, worktree TEXT, base_sha TEXT, head_sha TEXT,
            review_json TEXT, error TEXT, owner_pid INTEGER, owner_host TEXT,
            updated REAL NOT NULL, config_hash TEXT, checks_json TEXT, pr_url TEXT, attempts INTEGER NOT NULL DEFAULT 0);
INSERT INTO "tickets" VALUES('DEMO-001','{"id": "DEMO-001", "title": "Add a greeting function with behavior tests", "description": "Implement greeting(name) in greeting.py. Strip surrounding whitespace, return Hello, <name>!, and reject blank names with ValueError. Add focused unittest tests in test_greeting.py. Do not edit any other files.", "acceptance": ["greeting('' Manish '') returns ''Hello, Manish!''", "A blank name raises ValueError", "Tests fail for the intended behavior before implementation and pass afterward"], "paths": ["greeting.py", "test_greeting.py"], "depends_on": [], "role": "backend", "spec": {"ui": {"not_applicable": "This example adds no UI."}, "api": {"impact": "Public Python function interface described above", "acceptance": ["greeting('' Manish '') returns ''Hello, Manish!''"]}, "data": {"not_applicable": "No persisted data or schema changes."}, "cross_cutting": {"impact": "Input validation and reproducible regression tests", "acceptance": ["No network or external side effects"]}}}','PENDING',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,1798136057.4596362,NULL,NULL,NULL,0);
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('events',3);
COMMIT;
