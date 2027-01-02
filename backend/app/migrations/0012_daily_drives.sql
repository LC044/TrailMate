CREATE TABLE temporary_stops (
    trip_id TEXT PRIMARY KEY REFERENCES trip_meta(trip_id) ON DELETE CASCADE,
    name TEXT NOT NULL, lat REAL NOT NULL, lng REAL NOT NULL,
    created_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE TABLE drive_legs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL REFERENCES trip_meta(trip_id) ON DELETE CASCADE,
    trip_day INTEGER NOT NULL, source TEXT NOT NULL,
    started_at TEXT NOT NULL, ended_at TEXT NOT NULL,
    start_place TEXT NOT NULL, end_place TEXT NOT NULL,
    start_event INTEGER REFERENCES timeline_events(id) ON DELETE SET NULL,
    end_event INTEGER REFERENCES timeline_events(id) ON DELETE SET NULL,
    distance_km REAL NOT NULL DEFAULT 0,
    finished INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_drive_legs_day ON drive_legs(trip_id, trip_day, id);
ALTER TABLE telemetry_logs ADD COLUMN trip_day INTEGER;
UPDATE telemetry_logs SET trip_day=max(1,1+CAST(julianday(date(recorded_at))-julianday(
    (SELECT started_date FROM trip_meta t WHERE t.trip_id=telemetry_logs.trip_id)) AS INTEGER));
CREATE INDEX idx_track_day ON telemetry_logs(trip_id,trip_day,recorded_at);
