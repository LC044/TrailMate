"""Local replay. CSV fields: second,speed_kmh,heading_deg[,lat,lng,altitude_m,night,fresh,speech,scene,interrupt].
Times are integer seconds relative to the first video frame. Supply one fix every 1–3 seconds.
Run from the repository with backend/.venv/Scripts/python scripts/replay_companion.py --help.
"""

import argparse
import asyncio
import csv
import gc
import json
import math
import sys
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.blackboard import WorldStateBlackboard
from app.brain.cognition import Cognition
from app.brain.companion import TripCompanion
from app.brain.drive_events import DriveEvents
from app.brain.drive_preview import motion
from app.brain.gatekeeper import AttentionGatekeeper
from app.brain.llm_router import ResolvedLLMEndpoint
from app.config import settings
from app.memory import ensure_trip


def example():
    for t in range(3601):
        speed = 100
        if 598 <= t < 1200:
            speed = max(45, 100 - 14 * (t - 597))
        if 1200 <= t < 1500:
            speed = 30 if t % 40 < 20 else 15
        yield {
            "second": t,
            "speed_kmh": speed,
            "heading_deg": (4 * min(180, max(0, t - 800))) % 360,
            "speech": {130: "我喜欢听老歌", 1550: "我在听歌", 2800: "继续聊"}.get(
                t, ""
            ),
            "scene": {606: "湖泊", 790: "远处的山谷", 930: "雪山"}.get(t, ""),
        }


def router():
    ep = ResolvedLLMEndpoint(
        "chat",
        "http://127.0.0.1:11434/v1",
        "ollama",
        "qwen3.5:9b",
        "replay",
        True,
        True,
        False,
        45,
    )
    return SimpleNamespace(
        resolve_cloud_endpoint=lambda *a, **k: None,
        resolve_local_endpoint=lambda *a, **k: ep,
        resolve_scout_endpoint=lambda **k: ep,
        first_token_timeout_sec=45,
    )


async def replay(rows, db, video=None, model=False, wav=None):
    ensure_trip(db, "preview")
    board = WorldStateBlackboard(trip_id="preview", trip_day=1)
    buddy = TripCompanion(db, "preview")
    history = []
    detector = DriveEvents()
    journal = []
    events = []
    brain = tts = scout = None
    repo = SimpleNamespace(db_path=db, get_route_context=lambda *a, **kw: {})
    recall = SimpleNamespace(recall_for_turn=lambda *a, **kw: {})

    async def dispatch(kind, priority, prompt, photo):
        line = prompt
        if prompt.startswith("【"):
            line = None
            if brain:
                line = "".join(
                    [
                        s
                        async for s, _ in brain.stream_reply(
                            prompt, board, [], {"rapport": buddy.rapport}
                        )
                    ]
                )
        event = {
            "second": t,
            "kind": kind,
            "priority": priority,
            "text": line,
            "driving": board.driving.label,
        }
        events.append(event)
        if tts and line:
            audio, _ = await tts._synthesize_local_offline(line)
            path = wav / f"{t:06d}-{kind}.wav"
            path.write_bytes(audio)
            event["wav"] = str(path)

    gate = AttentionGatekeeper(settings, board, repo, recall, dispatch)
    gate.companion = buddy
    gate.cognition = Cognition(buddy, 90)
    gate.mark_user_active(1000)
    if model:
        from app.brain.fast_brain import FastBrain

        brain = FastBrain(settings, repo, recall, llm_router=router())
        brain.network_tier = "L3"
        brain._resolved_local_model = "qwen3.5:9b"
    if wav:
        from app.tts.tts_router import TTSRouter

        wav.mkdir(parents=True, exist_ok=True)
        tts = TTSRouter(
            sherpa_tts_dir=settings.sherpa_tts_model_dir, voice_preset="yunxi"
        )
    if video:
        import cv2
        from app.brain.vision_scout import (
            CALIBRATED_SCOUT_PROMPT,
            ManeuverAndVisionScout,
            compute_scene_novelty,
            compute_windshield_features,
            encode_image_data_url,
            normalize_scout_classification,
        )
        from PIL import Image

        async def local():
            return "qwen3.5:9b"

        scout = ManeuverAndVisionScout(
            settings, board, None, router(), None, local, dispatch
        )
        cap = cv2.VideoCapture(str(video))
        if not cap.isOpened():
            raise ValueError("无法打开视频")
    previous = None
    last = -1
    next_tick = next_frame = next_model = 0
    last_state = None
    last_frame = -100
    stats = Counter()
    try:
        for row in rows:
            t = int(row["second"])
            if t <= last or t < 0:
                raise ValueError("时间必须是递增的非负整数秒")
            last = t
            now = t + 1000
            speed = float(row["speed_kmh"])
            heading = float(row["heading_deg"])
            if not (0 <= speed <= 350 and 0 <= heading <= 360):
                raise ValueError("无效速度或航向")
            values = {
                k: float(row[k])
                for k in ("lat", "lng", "altitude_m", "continuous_driving_min")
                if row.get(k) not in (None, "")
            }
            if not all(math.isfinite(v) for v in values.values()):
                raise ValueError("无效轨迹")
            motion(
                board,
                t,
                speed,
                heading,
                str(row.get("night")) == "1",
                str(row.get("fresh")) != "0",
                altitude_source="sensor" if "altitude_m" in values else "unknown",
                **values,
            )
            for event in detector.sample(
                "preview",
                now,
                speed if board.gps_fix_fresh else None,
                heading,
                board.altitude_m,
                board.altitude_source,
                board.driving.label == "反复走停",
            ):
                gate.observe_drive(event.kind, now)
                journal.append(
                    {
                        "second": t,
                        "kind": event.kind,
                        "title": event.title,
                        "detail": event.detail,
                        "roll": event.roll,
                        "pitch": event.pitch,
                    }
                )
            scene = row.get("scene", "")
            if row.get("speech"):
                gate.mark_user_active(now, row["speech"])
                buddy.listen(row["speech"], board, "neutral", now)
                stats["speech"] += 1
            if str(row.get("interrupt")) == "1":
                gate.interrupted(now)
                stats["interrupt"] += 1
            if video and t >= next_frame:
                next_frame = t + 3
                cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
                ok, frame = cap.read()
                if ok:
                    last_frame = t
                    stats["frames"] += 1
                    img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                    feat = compute_windshield_features(img)
                    change = compute_scene_novelty(previous, feat)
                    if (
                        model
                        and not scene
                        and t >= next_model
                        and (previous is None or change["novelty"] >= 0.115)
                        and gate.can_emit_proactive("P2", now)
                    ):
                        previous = feat
                        next_model = t + 60
                        result = await scout.analyze_with_scout(
                            encode_image_data_url(img), CALIBRATED_SCOUT_PROMPT
                        )
                        speak, score, _, _, _, detail = normalize_scout_classification(
                            result
                        )
                        stats["vision_calls"] += 1
                        if result.get("_error"):
                            stats["vision_errors"] += 1
                        if speak and score >= 8 and detail:
                            scene = detail
                else:
                    stats["missing_frames"] += 1
            board.live_views = ("front",) if t - last_frame < 3 else ()
            if scene:
                accepted = gate.queue_scene(
                    "scout_periodic_discovery", f"【画面】亲眼看到：『{scene}』", now
                )
                stats["scene_queued" if accepted else "scene_skipped"] += 1
            state = (board.driving.label, gate.chat_hold(now))
            if state != last_state:
                history.append({"second": t, "driving": state[0], "hold": state[1]})
                last_state = state
            if t >= next_tick or scene:
                if t >= next_tick:
                    next_tick = t + 10
                if not gate.chat_hold(now) and board.gps_fix_fresh:
                    await buddy.returns.prepare(board, now)
                await gate.evaluate_once(now)
    finally:
        if video:
            cap.release()
        if brain:
            await brain.stop()
    if last < 0:
        raise ValueError("没有轨迹点")
    return {
        "duration": last,
        "counts": dict(stats),
        "dispatched": len(events),
        "timeline": events,
        "driving_events": journal,
        "motion": history,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--track", type=Path, help="轨迹 CSV，省略时使用一小时合成轨迹")
    p.add_argument("--video", type=Path, help="本地行车视频，首帧对应轨迹第 0 秒")
    p.add_argument(
        "--model",
        action="store_true",
        help="用本机 Ollama qwen3.5:9b 分析变化画面并生成非固定台词",
    )
    p.add_argument("--wav", type=Path, help="用本机离线语音合成台词到指定目录")
    p.add_argument("--report", type=Path, default=Path("companion-replay.json"))
    args = p.parse_args()
    if args.video and (not args.track or not args.video.is_file()):
        p.error("视频必须是本地文件，并配套传入 --track")
    rows = (
        list(csv.DictReader(args.track.read_text(encoding="utf-8-sig").splitlines()))
        if args.track
        else example()
    )
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
        result = asyncio.run(
            replay(rows, Path(root) / "preview.db", args.video, args.model, args.wav)
        )
        gc.collect()
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(args.report, result["dispatched"], result["counts"])


if __name__ == "__main__":
    main()
