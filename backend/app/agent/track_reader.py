"""Trusted read-only host helper. Fixed SQL, no user-provided code or paths."""

import io
import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path


def snapshot(request):
    if hasattr(os, "nice"):
        os.nice(10)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import track

    stream = io.BytesIO() if request["export"] else None
    trip = request["trip"]

    def capture(rows):
        nonlocal stream
        if stream:
            stream.write(
                b'<gpx version="1.1" creator="TrailMate" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
            )
        # Reduce short CPU bursts during concurrent voice synthesis. Bound
        # pauses on longer recordings so the reader can still meet its deadline.
        for index, (stamp, lat, lng, elevation) in enumerate(rows):
            if index and index % 1024 == 0 and index <= 65536:
                time.sleep(0.025)
            if stream is not None:
                try:
                    timestamp = datetime.fromisoformat(stamp).isoformat()
                    ele = (
                        f"<ele>{float(elevation)}</ele>"
                        if elevation is not None
                        else ""
                    )
                    stream.write(
                        (
                            f'<trkpt lat="{float(lat)}" lon="{float(lng)}">{ele}'
                            f"<time>{timestamp}</time></trkpt>"
                        ).encode()
                    )
                except (ValueError, TypeError):
                    stream = None
                if stream is not None and stream.tell() > 64 * 1024 * 1024 - 64:
                    stream = None
            yield stamp, lat, lng, elevation
        if stream is not None:
            stream.write(b"</trkseg></trk></gpx>")

    with closing(sqlite3.connect(request["uri"], uri=True)) as db:
        db.execute("BEGIN")
        simulated = not bool(
            db.execute(
                "SELECT 1 FROM telemetry_logs WHERE trip_id=? AND is_simulated=0 LIMIT 1",
                (trip,),
            ).fetchone()
        )
        rows = db.execute(
            """SELECT recorded_at,lat,lng,altitude_m FROM telemetry_logs
            WHERE trip_id=? AND is_simulated=? ORDER BY recorded_at,id""",
            (trip, simulated),
        )
        stats = track.summarize(capture(rows))
    return {"stats": stats, "simulated": simulated}, stream


if __name__ == "__main__":
    result, stream = snapshot(json.load(sys.stdin))
    sys.stdout.buffer.write(json.dumps(result, allow_nan=False).encode() + b"\n")
    if stream is not None:
        sys.stdout.buffer.write(stream.getbuffer())
