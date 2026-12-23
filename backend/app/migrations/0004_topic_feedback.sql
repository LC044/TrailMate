-- Single vehicle-wide opt-in. Absence of a row means no cross-trip learning.
CREATE TABLE IF NOT EXISTS topic_feedback (
    topic TEXT PRIMARY KEY CHECK(topic IN ('meal','snow','daylight')),
    weight INTEGER NOT NULL DEFAULT 0 CHECK(weight BETWEEN -3 AND 3)
);
