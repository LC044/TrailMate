CREATE TABLE agent_observations (
 id TEXT PRIMARY KEY, evidence_id TEXT NOT NULL REFERENCES agent_evidence ON DELETE CASCADE,
 category TEXT NOT NULL, quote TEXT NOT NULL, state TEXT NOT NULL, updated_at INTEGER NOT NULL,
 UNIQUE(evidence_id,category,quote)
);
CREATE TABLE agent_sources (
 task_id TEXT NOT NULL REFERENCES agent_tasks ON DELETE CASCADE,
 evidence_id TEXT NOT NULL REFERENCES agent_evidence ON DELETE CASCADE,
 PRIMARY KEY(task_id,evidence_id)
);
CREATE INDEX agent_sources_evidence ON agent_sources(evidence_id);
CREATE TABLE agent_cursors (
 trip_id TEXT NOT NULL, epoch INTEGER NOT NULL, kind TEXT NOT NULL, last_id INTEGER NOT NULL,
 updated_at INTEGER NOT NULL, PRIMARY KEY(trip_id,epoch,kind)
);
CREATE TABLE agent_topics (
 id TEXT PRIMARY KEY, evidence_id TEXT NOT NULL REFERENCES agent_evidence ON DELETE CASCADE,
 trip_id TEXT NOT NULL, day INTEGER NOT NULL, word TEXT NOT NULL, subject TEXT NOT NULL,
 section TEXT NOT NULL, expires_at INTEGER NOT NULL, heard_at INTEGER,
 UNIQUE(evidence_id,day,word)
);
CREATE INDEX agent_topics_trip ON agent_topics(trip_id,day,expires_at);
CREATE TABLE agent_cleanup (
 thread_id TEXT PRIMARY KEY, queued_at INTEGER NOT NULL
);
CREATE TRIGGER agent_remove_run AFTER DELETE ON agent_runs BEGIN
 INSERT OR IGNORE INTO agent_cleanup VALUES(OLD.thread_id, CAST(strftime('%s','now') AS INTEGER)*1000);
END;
CREATE TRIGGER agent_remove_source BEFORE DELETE ON dialogue_turns BEGIN
 UPDATE agent_evidence SET revoked_at=CAST(strftime('%s','now') AS INTEGER)*1000
 WHERE trip_id=OLD.trip_id AND source_type='dialogue' AND source_id=OLD.turn_uid;
END;
CREATE TRIGGER agent_revoke AFTER UPDATE OF revoked_at ON agent_evidence
WHEN NEW.revoked_at IS NOT NULL AND OLD.revoked_at IS NULL
BEGIN
 DELETE FROM agent_tasks WHERE task_id IN (SELECT task_id FROM agent_sources WHERE evidence_id=NEW.evidence_id);
 DELETE FROM agent_topics WHERE evidence_id=NEW.evidence_id;
 DELETE FROM agent_observations WHERE evidence_id=NEW.evidence_id;
 DELETE FROM agent_commitments WHERE origin_id=NEW.evidence_id;
END;
