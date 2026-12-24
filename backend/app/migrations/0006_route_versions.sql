-- Include direct profile edits and calendar rollover, even when no Worker is running.
CREATE TRIGGER agent_profile_route AFTER UPDATE ON trip_meta
WHEN NEW.route_mode IS NOT OLD.route_mode OR NEW.origin_name IS NOT OLD.origin_name
 OR NEW.destination_name IS NOT OLD.destination_name OR NEW.route_summary IS NOT OLD.route_summary
BEGIN
 INSERT OR IGNORE INTO agent_trip_state(trip_id) VALUES(NEW.trip_id);
 UPDATE agent_trip_state SET route_revision=route_revision+1 WHERE trip_id=NEW.trip_id;
 DELETE FROM route_geometries WHERE trip_id=NEW.trip_id;
END;

CREATE TRIGGER agent_profile_inputs AFTER UPDATE ON trip_meta
WHEN NEW.custom_guide_doc IS NOT OLD.custom_guide_doc OR NEW.current_day IS NOT OLD.current_day
 OR NEW.started_date IS NOT OLD.started_date
BEGIN
 UPDATE agent_trip_state SET evidence_revision=evidence_revision+1 WHERE trip_id=NEW.trip_id;
END;

CREATE TRIGGER agent_stale_runs AFTER UPDATE ON agent_trip_state
WHEN NEW.route_revision<>OLD.route_revision OR NEW.evidence_revision<>OLD.evidence_revision
 OR NEW.consent_revision<>OLD.consent_revision
BEGIN
 INSERT INTO agent_events(task_id,revision,event_key,type,summary,at_ms)
 SELECT t.task_id,r.revision,lower(hex(randomblob(16))),'stale','INPUT_CHANGED',CAST(strftime('%s','now') AS INTEGER)*1000
 FROM agent_tasks t JOIN agent_runs r ON r.task_id=t.task_id AND r.revision=t.current_revision
 WHERE t.trip_id=NEW.trip_id AND t.epoch=NEW.epoch AND r.status IN
 ('queued','running','waiting_network','waiting_input','paused','waiting_approval');
 UPDATE agent_runs SET status='stale',lease_token=NULL,lease_until=NULL,reason='INPUT_CHANGED',
 updated_at=CAST(strftime('%s','now') AS INTEGER)*1000
 WHERE task_id IN (SELECT task_id FROM agent_tasks WHERE trip_id=NEW.trip_id AND epoch=NEW.epoch)
 AND status IN ('queued','running','waiting_network','waiting_input','paused','waiting_approval');
 UPDATE agent_proposals SET status='stale' WHERE status='pending' AND result_id IN
 (SELECT a.result_id FROM agent_results a JOIN agent_tasks t USING(task_id)
 JOIN agent_runs r ON r.task_id=a.task_id AND r.revision=a.revision
 WHERE t.trip_id=NEW.trip_id AND r.status='stale');
END;
