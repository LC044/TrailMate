ALTER TABLE agent_trip_state ADD COLUMN review_enabled INTEGER NOT NULL DEFAULT 1;
ALTER TABLE agent_trip_state ADD COLUMN review_floor INTEGER NOT NULL DEFAULT 0;
CREATE TABLE agent_object_cleanup (
 object_key TEXT PRIMARY KEY
);
CREATE TRIGGER agent_cleanup_object AFTER DELETE ON agent_artifacts BEGIN
 INSERT OR IGNORE INTO agent_object_cleanup VALUES(OLD.object_key);
END;
CREATE TRIGGER agent_retire_topics AFTER UPDATE OF state,quote ON agent_observations
WHEN NEW.state='muted' OR NEW.quote<>OLD.quote
BEGIN
 DELETE FROM agent_tasks WHERE task_id IN
 (SELECT task_id FROM agent_sources WHERE evidence_id=NEW.evidence_id);
 DELETE FROM agent_topics WHERE evidence_id=NEW.evidence_id;
END;
