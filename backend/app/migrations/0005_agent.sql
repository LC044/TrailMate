CREATE TABLE agent_trip_state (
 trip_id TEXT PRIMARY KEY, epoch INTEGER NOT NULL DEFAULT 1,
 route_revision INTEGER NOT NULL DEFAULT 1, consent_revision INTEGER NOT NULL DEFAULT 1,
 evidence_revision INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE agent_tasks (
 task_id TEXT PRIMARY KEY, trip_id TEXT NOT NULL, epoch INTEGER NOT NULL,
 current_revision INTEGER NOT NULL, source TEXT NOT NULL, request_key TEXT NOT NULL,
 kind TEXT NOT NULL, created_at INTEGER NOT NULL, priority INTEGER NOT NULL,
 UNIQUE(trip_id,epoch,request_key)
);
CREATE TABLE agent_runs (
 task_id TEXT NOT NULL REFERENCES agent_tasks ON DELETE CASCADE, revision INTEGER NOT NULL,
 status TEXT NOT NULL, input TEXT NOT NULL, route_revision INTEGER NOT NULL,
 consent_revision INTEGER NOT NULL, evidence_revision INTEGER NOT NULL,
 attempt INTEGER NOT NULL DEFAULT 0, lease_token TEXT, lease_until INTEGER,
 thread_id TEXT NOT NULL UNIQUE, graph_version INTEGER NOT NULL DEFAULT 1,
 created_at INTEGER NOT NULL, deadline INTEGER NOT NULL, next_at INTEGER NOT NULL DEFAULT 0,
 updated_at INTEGER NOT NULL, reason TEXT, metrics TEXT NOT NULL DEFAULT '{}',
 PRIMARY KEY(task_id,revision)
);
CREATE INDEX agent_ready ON agent_runs(status,next_at,lease_until);
CREATE TABLE agent_events (
 seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, revision INTEGER NOT NULL,
 event_key TEXT NOT NULL, type TEXT NOT NULL, summary TEXT NOT NULL, at_ms INTEGER NOT NULL,
 UNIQUE(task_id,revision,event_key),
 FOREIGN KEY(task_id,revision) REFERENCES agent_runs ON DELETE CASCADE
);
CREATE TABLE agent_actions (
 task_id TEXT NOT NULL REFERENCES agent_tasks ON DELETE CASCADE, request_id TEXT NOT NULL,
 digest TEXT NOT NULL, response TEXT NOT NULL, PRIMARY KEY(task_id,request_id)
);
CREATE TABLE agent_results (
 result_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, revision INTEGER NOT NULL, kind TEXT NOT NULL,
 payload TEXT NOT NULL, evidence_refs TEXT NOT NULL, valid_until INTEGER NOT NULL, digest TEXT NOT NULL,
 UNIQUE(task_id,revision), FOREIGN KEY(task_id,revision) REFERENCES agent_runs ON DELETE CASCADE
);
CREATE TABLE agent_proposals (
 proposal_id TEXT PRIMARY KEY, result_id TEXT NOT NULL REFERENCES agent_results ON DELETE CASCADE,
 route_revision INTEGER NOT NULL, digest TEXT NOT NULL, status TEXT NOT NULL,
 expires_at INTEGER NOT NULL, approved_by TEXT, decision_at INTEGER
);
CREATE TABLE agent_decisions (
 decision_id TEXT PRIMARY KEY, proposal_id TEXT NOT NULL REFERENCES agent_proposals ON DELETE CASCADE,
 actor_id TEXT NOT NULL, revision INTEGER NOT NULL, digest TEXT NOT NULL, nonce_hash TEXT,
 expires_at INTEGER NOT NULL, request_id TEXT, decision TEXT, decided_at INTEGER,
 UNIQUE(actor_id,request_id)
);
CREATE TABLE agent_effects (
 effect_key TEXT PRIMARY KEY, proposal_id TEXT UNIQUE NOT NULL, old_revision INTEGER NOT NULL,
 new_revision INTEGER NOT NULL, receipt TEXT NOT NULL, committed_at INTEGER NOT NULL
);
CREATE TABLE agent_artifacts (
 artifact_id TEXT PRIMARY KEY, result_id TEXT NOT NULL REFERENCES agent_results ON DELETE CASCADE,
 object_key TEXT NOT NULL UNIQUE, mime TEXT NOT NULL, bytes INTEGER NOT NULL,
 digest TEXT NOT NULL, status TEXT NOT NULL, expires_at INTEGER NOT NULL
);
CREATE TABLE agent_evidence (
 evidence_id TEXT PRIMARY KEY, trip_id TEXT NOT NULL, epoch INTEGER NOT NULL,
 source_type TEXT NOT NULL, source_id TEXT NOT NULL, version INTEGER NOT NULL,
 observed_at INTEGER NOT NULL, expires_at INTEGER, revoked_at INTEGER,
 UNIQUE(trip_id,epoch,source_type,source_id,version)
);
CREATE TABLE agent_commitments (
 id TEXT PRIMARY KEY, trip_id TEXT NOT NULL, epoch INTEGER NOT NULL, origin_id TEXT NOT NULL,
 kind TEXT NOT NULL, state TEXT NOT NULL, condition TEXT NOT NULL, due_at INTEGER,
 completed_by TEXT, trigger_id TEXT, task_id TEXT, UNIQUE(trip_id,epoch,origin_id,kind)
);
