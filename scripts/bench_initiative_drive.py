"""Replay an entire drive at sparse intervals. No network except loopback Ollama."""
import argparse
import asyncio
from collections import Counter
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import AsyncMock, Mock

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app.blackboard import WorldStateBlackboard
from backend.app.brain.companion import TripCompanion
from backend.app.brain.gatekeeper import AttentionGatekeeper
from backend.app.brain.llm_router import ResolvedLLMEndpoint
from backend.app.brain.vision_scout import ManeuverAndVisionScout
from backend.app.config import settings
from backend.app.memory import ensure_trip, TimelineService
from backend.app.sensors.camera_rig import CameraRigService


def frame(path, second):
    data = subprocess.check_output([
        "ffmpeg", "-nostdin", "-loglevel", "error", "-ss", str(second), "-noaccurate_seek",
        "-i", str(path), "-frames:v", "1", "-vf", "scale=960:540", "-an", "-f", "image2pipe",
        "-vcodec", "mjpeg", "-"
    ])
    return Image.open(BytesIO(data)).convert("RGB") if data else None


async def run(root, path, step):
    duration = int(float(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)
    ])))
    db = root / "mock.db"
    ensure_trip(db, "drive")
    bb = WorldStateBlackboard(trip_id="drive", trip_day=5, speed_kmh=55, cognitive_load="low",
                              local_time_str="10:00", gps_source="mock_g318", current_section="仿真段")
    events = []
    counts = Counter()
    recall = Mock()
    recall.recall_for_turn.return_value = {}

    async def heard(kind, priority, prompt, photo):
        events.append([second, priority, kind])
        return True

    gate = AttentionGatekeeper(settings, bb, Mock(db_path=db), recall, heard)
    gate.roadbook.get_route_context.return_value = {}
    gate.companion = TripCompanion(db, "drive")
    gate.mark_user_active(1000)
    router = Mock()
    model = "qwen3.5:9b"
    router.resolve_scout_endpoint.return_value = ResolvedLLMEndpoint(
        "scout", "http://127.0.0.1:11434/v1", "ollama", model, "local", True, True, False, 40
    )
    rig = CameraRigService(root, {"front": "mock"})

    def queue(kind, prompt, captured, lifetime):
        age = time.monotonic() - captured
        return gate.queue_scene(kind, prompt, now, captured=now-age, lifetime=lifetime)

    async def direct(kind, priority, prompt, photo):
        if not gate.can_emit_proactive(priority, now, kind=kind):
            return False
        gate.record_external_proactive(priority, now)
        return await heard(kind, priority, prompt, photo)

    scout = ManeuverAndVisionScout(settings, bb, rig, router, TimelineService(db, "drive"),
                                  AsyncMock(return_value=model), direct, gatekeeper=gate, on_scene=queue)
    for second in range(0, duration, 10):
        now = 1000 + second
        bb.silence_min = bb.continuous_driving_min = second / 60
        if second % step == 0:
            image = frame(path, second)
            if image:
                rig.inject_external_frame("front", image)
                result = await scout.on_telemetry_tick({"speed_kmh": 55, "heading_deg": 0}, now_mono=now)
                counts[(result or {}).get("event", "quiet")] += 1
        await gate.evaluate_once(now)
    print(json.dumps(dict(duration=duration, sample_step=step, counts=counts, events=events)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("video", type=Path)
    parser.add_argument("--step", type=int, default=60)
    args = parser.parse_args()
    if args.step <= 0 or args.step % 10:
        parser.error("step must be a positive multiple of 10 seconds")
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        asyncio.run(run(Path(folder), args.video, args.step))
