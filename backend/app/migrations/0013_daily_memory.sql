CREATE TABLE daily_visits (
    event_id INTEGER PRIMARY KEY REFERENCES timeline_events(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    arrived_at TEXT NOT NULL,
    activity TEXT NOT NULL DEFAULT ''
);
INSERT INTO daily_visits(event_id,source,arrived_at)
SELECT d.end_event,d.source,d.ended_at FROM drive_legs d
JOIN timeline_events e ON e.id=d.end_event AND e.trip_id=d.trip_id
WHERE e.event_type='parking_start' AND d.finished=1;
CREATE INDEX idx_drives_started ON drive_legs(trip_id,started_at);
CREATE INDEX idx_visits_arrived ON daily_visits(arrived_at);
