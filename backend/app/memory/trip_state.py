"""SQLite trip state and runtime connections."""

import sqlite3
from pathlib import Path

from ..database import migrate_database


def connect_memory_db(db_path: Path | str, *, nonblocking: bool = False) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=0 if nonblocking else 15.0)
    conn.row_factory = sqlite3.Row
    if not nonblocking:
        conn.execute("PRAGMA busy_timeout = 8000;")
    if str(db_path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def ensure_trip(db_path: Path, trip_id: str = "202701_xian_lhasa_g318") -> int:
    """Create a trip on demand and return its current day."""
    if not db_path.exists():
        migrate_database(db_path)
    with connect_memory_db(db_path) as conn:
        row = conn.execute("SELECT current_day FROM trip_meta WHERE trip_id = ?", (trip_id,)).fetchone()
        if row is None:
            conn.execute("INSERT INTO trip_meta (trip_id, vehicle_nickname) VALUES (?, '座驾') ON CONFLICT DO NOTHING", (trip_id,))
            row = conn.execute("SELECT current_day FROM trip_meta WHERE trip_id = ?", (trip_id,)).fetchone()
        return int(row["current_day"])


def get_or_set_trip_day(db_path: Path, trip_id: str, new_day: int | None = None) -> int:
    with connect_memory_db(db_path) as conn:
        if new_day is not None:
            day_val = max(1, min(30, int(new_day)))
            conn.execute(
                """
                INSERT INTO trip_meta (trip_id, current_day, vehicle_nickname, updated_at)
                VALUES (?, ?, '座驾', datetime('now', 'localtime'))
                ON CONFLICT(trip_id) DO UPDATE SET
                    current_day = excluded.current_day,
                    updated_at = datetime('now', 'localtime')
                """,
                (trip_id, day_val),
            )
            conn.commit()
            return day_val
        row = conn.execute("SELECT current_day FROM trip_meta WHERE trip_id = ?", (trip_id,)).fetchone()
        return int(row["current_day"]) if row else 1
