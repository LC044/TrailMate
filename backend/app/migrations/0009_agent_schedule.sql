CREATE TABLE agent_schedule (
 task_id TEXT PRIMARY KEY REFERENCES agent_tasks ON DELETE CASCADE,
 due_day INTEGER NOT NULL,
 due_minute INTEGER NOT NULL,
 source_turn TEXT NOT NULL,
 completed_by TEXT
);
CREATE TABLE agent_change_state (
 trip_id TEXT NOT NULL, epoch INTEGER NOT NULL, baseline TEXT NOT NULL,
 stopped_since INTEGER, last_assessment INTEGER, last_signature TEXT,
 PRIMARY KEY(trip_id,epoch)
);
CREATE TRIGGER agent_drop_photo_request BEFORE DELETE ON dialogue_turns BEGIN
 UPDATE agent_evidence SET revoked_at=CAST(strftime('%s','now') AS INTEGER)*1000
 WHERE trip_id=OLD.trip_id AND source_type='photo_request' AND source_id=OLD.turn_uid;
END;
