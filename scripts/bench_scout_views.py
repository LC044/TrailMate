"""Replay three local photos through the real observer, an isolated DB and ZIP export."""
import argparse
import asyncio
import gc
import io
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock
from zipfile import ZipFile
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app.blackboard import WorldStateBlackboard
from backend.app.brain.llm_router import ResolvedLLMEndpoint
from backend.app.brain.vision_scout import ManeuverAndVisionScout
from backend.app.memory import ensure_trip, TimelineService
from backend.app.roadbook.trip_manager import TripManager
from backend.app.sensors.camera_rig import CameraRigService


async def replay(root, photos):
    db = root / "sim.db"
    ensure_trip(db, "mock")
    rig = CameraRigService(root, {"front": "mock", "left": "mock", "right": "mock"})
    bb = WorldStateBlackboard(trip_id="mock", current_section="山谷", altitude_m=3000, silence_min=2)
    model = "qwen3.5:9b"
    router = Mock()
    router.resolve_scout_endpoint.return_value = ResolvedLLMEndpoint(
        "scout", "http://127.0.0.1:11434/v1", "ollama", model, "local", True, True, False, 35
    )
    timeline = TimelineService(db, "mock")
    talk = AsyncMock(return_value=True)
    scout = ManeuverAndVisionScout(
        None, bb, rig, router, timeline, AsyncMock(return_value=model), talk, lambda: busy
    )
    images = []
    for path in sorted(photos.glob("*.jpg"))[:3]:
        with Image.open(path) as im:
            images.append(im.convert("RGB"))
    if len(images) != 3:
        raise ValueError("Three local JPGs required in order: pass, valley, road")
    black = Image.new("RGB", (640, 360))
    for t, busy, front, left, right in [
        (100, True, 2, 1, 0),
        (110, False, 2, None, 0),
        (140, False, 2, None, 0),
        (170, False, 2, None, 0),
        (200, False, 2, None, 0),
        (230, False, 2, None, 0),
    ]:
        for slot, index in zip(("front", "left", "right"), (front, left, right)):
            rig.inject_external_frame(slot, black if index is None else images[index])
        bb.silence_min = 0.1 if t <= 110 else 2
        bb.lat = 29 + t / 10000
        result = await scout.on_telemetry_tick(dict(speed_kmh=55, heading_deg=30), now_mono=t)
        print(
            json.dumps(
                dict(
                    t=t,
                    busy=busy,
                    event=(result or {}).get("event"),
                    slot=(result or {}).get("camera_slot"),
                    pending=list(scout.visual.pending),
                    report=scout.last_scout_report.get("_raw"),
                    detail=(result or {}).get("topic"),
                    calls=talk.await_count,
                    photos=len(timeline.list_events()),
                ),
                ensure_ascii=False,
            ),
            flush=True,
        )
    events = timeline.list_events()
    bundle, _ = TripManager(db, root).build_journal_zip_bundle("mock")
    with ZipFile(io.BytesIO(bundle)) as z:
        for e in events:
            assert "photos/" + Path(e["photo_path"]).name in z.namelist()
    print(
        json.dumps(
            [dict(title=e["title"], star=e["starred"], lat=e["lat"], summary=e["summary"]) for e in events],
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--photos", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        asyncio.run(replay(Path(tmp), args.photos))
        gc.collect()
