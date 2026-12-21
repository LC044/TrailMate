"""Exercise the real local periodic vision path without any cloud or live camera."""
import argparse
import asyncio
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app.blackboard import WorldStateBlackboard
from backend.app.brain.llm_router import ResolvedLLMEndpoint
from backend.app.brain.vision_scout import (
    CALIBRATED_SCOUT_PROMPT,
    ManeuverAndVisionScout,
    encode_image_data_url,
    normalize_scout_classification,
    compute_windshield_features,
    compute_scene_novelty,
)
from backend.app.sensors.camera_rig import CameraRigService


def frames(tmp, photos):
    rig = CameraRigService(trips_dir=tmp, slot_mapping={"front": "mock"}, enable_hybrid_uvc=False)
    for scene in ("clear_open_road", "slow_truck_ahead", "brake_hazard_herd", "scenic_golden_peak"):
        yield scene, rig._render_slot_mock_view("front", "模拟", 100, 28, 109, scene)
    for scene in ("plain", "queue", "cones", "snow", "fog", "tunnel", "blocked"):
        img = Image.new("RGB", (960, 540), "#90bdd9")
        d = ImageDraw.Draw(img)
        d.rectangle((0, 218, 960, 540), fill="#678451")
        d.polygon(
            [(392, 218), (568, 218), (950, 540), (10, 540)], fill="#51565a" if scene != "snow" else "#e9edf2"
        )
        for x in (105, 855):
            d.line((460 if x == 105 else 500, 218, x, 540), fill="#f7f6f3", width=5)
        for y in (243, 300, 400):
            d.line((480, y, 480, y + int((y - 218) * 0.48)), fill="#fcdd65", width=7)
        if scene == "queue":
            for y, w in [(246, 38), (267, 54), (305, 80), (390, 132)]:
                for x in (480 - w, 480 + w):
                    d.rounded_rectangle(
                        (x - w * 0.5, y - w * 0.72, x + w * 0.5, y),
                        radius=6,
                        fill="#cfcecd",
                        outline="#202125",
                        width=2,
                    )
                    d.rectangle((x - w * 0.36, y - w * 0.65, x + w * 0.36, y - w * 0.39), fill="#344960")
                    for side in (-1, 1):
                        cx = x + side * w * 0.37
                        d.rectangle(
                            (cx - w * 0.08, y - w * 0.28, cx + w * 0.08, y - w * 0.17), fill="#e32212"
                        )
                        d.rectangle((cx - w * 0.07, y, cx + w * 0.07, y + w * 0.08), fill="#222222")
        if scene == "cones":
            for x in (300, 397, 494, 591, 688):
                d.polygon([(x, 325), (x - 25, 399), (x + 25, 399)], fill="#fa6427")
                d.rectangle((x - 13, 361, x + 13, 372), fill="white")
                d.rectangle((x - 31, 397, x + 31, 404), fill="#202020")
        if scene == "fog":
            img = Image.blend(img, Image.new("RGB", img.size, "#e4e5e5"), 0.89)
        if scene == "tunnel":
            d.rectangle((0, 0, 960, 540), fill="#242328")
            for inset in range(0, 420, 70):
                d.arc(
                    (inset, 22 + inset // 2, 960 - inset, 800 - inset // 2), 180, 360, fill="#958664", width=4
                )
            d.polygon([(445, 324), (515, 324), (915, 540), (45, 540)], fill="#414344")
        if scene == "blocked":
            img = Image.new("RGB", img.size, "#191919")
        yield scene, img
    if photos:
        for n, p in enumerate(sorted(photos.glob("*.jpg")), 1):
            with Image.open(p) as im:
                yield f"photo_{n}", im.convert("RGB")


async def run(tmp, photos):
    router = Mock()
    model = "qwen3.5:9b"
    router.resolve_scout_endpoint.return_value = ResolvedLLMEndpoint(
        "scout", "http://127.0.0.1:11434/v1", "ollama", model, "local", True, True, False, 40
    )
    scout = ManeuverAndVisionScout(
        None, WorldStateBlackboard(), None, router, None, AsyncMock(return_value=model), AsyncMock()
    )
    anchor = None
    for name, img in frames(tmp, photos):
        feat = compute_windshield_features(img)
        if name == "plain":
            anchor = feat
        diff = compute_scene_novelty(anchor, feat)["novelty"]
        res = await scout.analyze_with_scout(
            encode_image_data_url(img, crop_hood=True), CALIBRATED_SCOUT_PROMPT
        )
        speak, score, kind, cat, _, detail = normalize_scout_classification(res)
        print(
            json.dumps(
                dict(
                    scene=name,
                    category=cat,
                    score=score,
                    speak=speak,
                    kind=kind,
                    detail=detail,
                    ms=res.get("_scout_latency_ms"),
                    error=bool(res.get("_error")),
                    novelty_vs_plain=diff,
                    road_change=compute_scene_novelty(anchor, feat)["road_change"],
                    dark=feat.sky_luma < 72 and feat.horizon_std < 26,
                ),
                ensure_ascii=False,
            ),
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--photos", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        asyncio.run(run(Path(tmp), args.photos))
