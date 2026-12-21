"""Local-only replay. Use anonymous clip numbers and omit frames, audio and location from results."""
import argparse
import asyncio
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app.blackboard import WorldStateBlackboard
from backend.app.brain.vision_scout import (
    ManeuverAndVisionScout,
    CALIBRATED_SCOUT_PROMPT,
    SCENIC_CATEGORIES,
    normalize_scout_classification,
    encode_image_data_url,
    compute_windshield_features,
)
from backend.app.brain.visual_memory import SCENERY_PROMPT, assess
from backend.app.brain.llm_router import ResolvedLLMEndpoint
from backend.app.sensors.camera_rig import CameraRigService
from backend.app.memory import ensure_trip, TimelineService


def decode(clip, path, start, count, root):
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-ss",
            str(start),
            "-i",
            str(path),
            "-vf",
            "fps=1/2:start_time=0,scale=960:540",
            "-frames:v",
            str(count),
            "-an",
            "-q:v",
            "2",
            "-start_number",
            "0",
            str(root / f"{clip}_%03d.jpg"),
        ],
        check=True,
    )


def decision(call):
    if not call["speak"]:
        return "quiet"
    if call["scope"] == "album" and call["category"] in SCENIC_CATEGORIES:
        return "scenery"
    return call["category"]


async def replay(root, frames, clip, slot, probes):
    db = root / "replay.db"
    ensure_trip(db, str(clip))
    rig = CameraRigService(root, {"front": "mock", "left": "mock", "right": "mock"})
    bb = WorldStateBlackboard(
        trip_id=str(clip), speed_kmh=55, silence_min=2, current_section="仿真段", altitude_m=500
    )
    model = "qwen3.5:9b"
    router = Mock()
    router.resolve_scout_endpoint.return_value = ResolvedLLMEndpoint(
        "scout", "http://127.0.0.1:11434/v1", "ollama", model, "local", True, True, False, 40
    )
    sink = AsyncMock(return_value=True)
    tl = TimelineService(db, str(clip))
    scout = ManeuverAndVisionScout(None, bb, rig, router, tl, AsyncMock(return_value=model), sink)
    active = scout.analyze_with_scout
    calls = []

    async def analyze(url, prompt):
        res = await active(url, prompt)
        ok, score, kind, category, _, detail = normalize_scout_classification(res)
        calls.append(
            dict(
                i=i,
                scope="road" if prompt == CALIBRATED_SCOUT_PROMPT else "album",
                category=category,
                subject=res.get("subject"),
                requested=res.get("should_speak"),
                score=score,
                speak=ok,
                ms=res.get("_scout_latency_ms"),
                detail=detail,
                error="_error" in res,
            )
        )
        return res

    scout.analyze_with_scout = analyze
    timeline = []
    files = sorted(frames.glob(f"{clip}_*.jpg"))
    if not files:
        raise FileNotFoundError(f"clip {clip}")
    for i, path in enumerate(files):
        with Image.open(path) as src:
            im = src.convert("RGB")
        if probes is not None:
            if i in probes:
                await analyze(
                    encode_image_data_url(im, crop_hood=slot == "front"),
                    CALIBRATED_SCOUT_PROMPT if slot == "front" else SCENERY_PROMPT,
                )
                call = calls[-1]
                call["expected"] = probes[i]
                call["match"] = not call["error"] and decision(call) == probes[i]
            continue
        if slot != "front":
            raise ValueError("Use fixed probes for side-only footage")
        rig.inject_external_frame("front", im)
        event = await scout.on_telemetry_tick({"speed_kmh": 55, "heading_deg": 0}, now_mono=100 + i * 2)
        f = compute_windshield_features(im)
        timeline.append(
            [
                i,
                f.sky_luma,
                f.horizon_std,
                f.horizon_sat,
                round(assess(im)[1], 2),
                scout._in_tunnel_confirmed,
                scout._fog_candidate_ticks,
                (event or {}).get("event"),
            ]
        )
    print(
        json.dumps(
            dict(
                clip=clip,
                frames=len(files),
                calls=calls,
                timeline=timeline,
                emitted=[c.args[0] for c in sink.await_args_list],
                saved=len(tl.list_events()),
            ),
            ensure_ascii=False,
        ),
        flush=True,
    )


async def main(args, tmp):
    frames = args.frames or tmp
    sources = {}
    for folder in args.folder:
        for path in folder.rglob("*.mp4"):
            if path.name.lower().startswith("dji_mimo"):
                sources.setdefault(path.stat().st_size, set()).add(path.resolve())
    for key, item in json.loads(args.manifest.read_text(encoding="utf-8-sig")).items():
        clip = int(key)
        if not args.probes and item.get("slot", "front") != "front":
            continue
        if not args.frames:
            matches = sources.get(item.get("bytes"), set())
            if "path" not in item and len(matches) != 1:
                raise ValueError(
                    f"clip {clip} needs exactly one matching file in --folder or an explicit path"
                )
            decode(clip, item.get("path") or next(iter(matches)), item.get("start", 0), item["count"], tmp)
        if len(list(frames.glob(f"{clip}_*.jpg"))) != item["count"]:
            raise ValueError(f"incomplete frame set for clip {clip}")
        probes = None
        if args.probes:
            probes = {int(i): label for i, label in item["expected"].items()}
            if not probes or not all(0 <= i < item["count"] for i in probes):
                raise ValueError(f"invalid probes for clip {clip}")
        await replay(tmp, frames, clip, item.get("slot", "front"), probes)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("manifest", type=Path)
    p.add_argument("--folder", action="append", default=[], type=Path)
    p.add_argument("--frames", type=Path)
    p.add_argument("--probes", action="store_true")
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        asyncio.run(main(p.parse_args(), Path(folder)))
