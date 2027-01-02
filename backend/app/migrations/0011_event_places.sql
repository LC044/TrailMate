ALTER TABLE timeline_events ADD COLUMN location_source TEXT NOT NULL DEFAULT '';
ALTER TABLE timeline_events ADD COLUMN location_address TEXT NOT NULL DEFAULT '';
ALTER TABLE timeline_events ADD COLUMN location_retry_at INTEGER NOT NULL DEFAULT 0;
CREATE INDEX idx_event_places_pending ON timeline_events(trip_id, location_source, location_retry_at, id);
CREATE INDEX idx_event_places_cache ON timeline_events(trip_id, lat, lng) WHERE location_source='amap';
