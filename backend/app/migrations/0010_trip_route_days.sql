-- Confirmed day plans are part of the trip, independent of temporary drafts.
CREATE TABLE trip_route_days (
    trip_id TEXT NOT NULL REFERENCES trip_meta(trip_id) ON DELETE CASCADE,
    route_revision INTEGER NOT NULL,
    trip_day INTEGER NOT NULL,
    start_order INTEGER NOT NULL,
    end_order INTEGER NOT NULL,
    depart_min INTEGER NOT NULL,
    finish_min INTEGER NOT NULL,
    drive_min INTEGER NOT NULL,
    stop_min INTEGER NOT NULL,
    reserve_min INTEGER NOT NULL,
    priced_at INTEGER NOT NULL,
    PRIMARY KEY(trip_id, trip_day)
);

CREATE TRIGGER retire_route_days AFTER UPDATE OF route_revision ON agent_trip_state
WHEN NEW.route_revision <> OLD.route_revision
BEGIN
    DELETE FROM trip_route_days WHERE trip_id=NEW.trip_id;
END;

CREATE TRIGGER retire_departure_days AFTER UPDATE OF started_date ON trip_meta
WHEN NEW.started_date IS NOT OLD.started_date
BEGIN
    DELETE FROM trip_route_days WHERE trip_id=NEW.trip_id;
END;
