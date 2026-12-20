"""
实车行车视频主动聊天回放与参数标定工具 (eval_dji_proactive_chat.py)：
- 支持直接读取大疆 Action / Pocket / 行车记录仪 `.mp4` 实拍视频序列；
- 按真实 1Hz 遥测节拍驱动生产级 `ManeuverAndVisionScout` + `AttentionGatekeeper` + 本机 Ollama `qwen3.5`；
- 完整输出：0-Token 初筛跳过统计、隧道出洞揭幕、浓雾护航唤醒、同类雪山防复读拦截，以及副驾实际说出口的自然搭话台词。

用法示例：
  cd backend
  uv run python ../scripts/eval_dji_proactive_chat.py
  uv run python ../scripts/eval_dji_proactive_chat.py --model qwen3.5:4b --proactivity lively_bestie
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

ROOT_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.blackboard import WorldStateBlackboard  # noqa: E402
from app.brain.gatekeeper import AttentionGatekeeper, PriorityTier  # noqa: E402
from app.brain.llm_router import LLMRouterManager  # noqa: E402
from app.brain.persona import build_system_prompt, extract_emotion_and_clean  # noqa: E402
from app.brain.vision_scout import ManeuverAndVisionScout, compute_frame_diff_ratio  # noqa: E402
from app.config import Settings  # noqa: E402
from app.memory import MemoryRecallEngine, TimelineService, ensure_trip  # noqa: E402
from app.roadbook import RoadbookRepository  # noqa: E402
from app.sensors.camera_rig import CameraRigService, _find_ffmpeg_bin  # noqa: E402

DEFAULT_DJI_DIR = Path(r"D:\Trailsnap\MobileBackup\vivo V2309A\2025\02")
DEFAULT_DRIVING_SEQUENCE = [
    ("城镇街巷起步", "DJI_20250205163013_0281_D.MP4", 2620.0),
    ("盘山爬升段(施工围挡➔雪谷)", "dji_mimo_20250209_110030_0_1739107135271_video.mp4", 3650.0),
    ("高海拔积雪弯道段", "dji_mimo_20250209_115212_0_1739107047735_video.mp4", 4080.0),
    ("垭口前云雾与穿山隧道段", "dji_mimo_20250209_115442_0_1739105753754_video.mp4", 4190.0),
    ("出隧道垭口经幡与浓雾临停段", "dji_mimo_20250209_115644_0_1739105736158_video.mp4", 4298.0),
]


def _probe_duration(video_path: Path, ffmpeg_bin: str | None) -> float:
    if ffmpeg_bin:
        ffprobe_cand = Path(ffmpeg_bin).with_name("ffprobe.exe" if sys.platform == "win32" else "ffprobe")
        if ffprobe_cand.is_file():
            res = subprocess.run(
                [
                    str(ffprobe_cand),
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(video_path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            try:
                return float(res.stdout.strip())
            except Exception:
                pass
    return CameraRigService._probe_video_duration_sync(video_path)


def _extract_cached_frame(task: tuple[Path, float, Path, str | None]) -> Path:
    vp, t_sec, out_jpg, ffmpeg_bin = task
    if out_jpg.is_file() and out_jpg.stat().st_size > 1500:
        return out_jpg
    if ffmpeg_bin:
        cmd = [
            ffmpeg_bin,
            "-y",
            "-loglevel",
            "error",
            "-ss",
            f"{t_sec:.2f}",
            "-i",
            str(vp),
            "-frames:v",
            "1",
            "-vf",
            "scale=960:-1",
            "-q:v",
            "4",
            str(out_jpg),
        ]
        subprocess.run(cmd, check=False)
    else:
        im = CameraRigService._decode_video_frame_at_sync(vp, t_sec, None)
        if im is not None:
            im.save(out_jpg, "JPEG", quality=82)
    return out_jpg


async def _synthesize_spoken_reply(
    ollama_model: str,
    blackboard: WorldStateBlackboard,
    proactive_prompt: str,
) -> tuple[str, str, int]:
    sys_prompt = build_system_prompt(
        blackboard=blackboard,
        memory_block="",
        personality="lively_cute",
        character_name="小豆",
        trip_profile={
            "vehicle_name": "SUV",
            "trip_title": "西安单人自驾川藏南线 G318 至拉萨",
            "origin_name": "西安",
            "destination_name": "拉萨",
            "route_summary": "西安 ➔ 成都 ➔ 康定折多山 ➔ 理塘 ➔ 拉萨",
        },
    )
    t0 = time.monotonic()
    async with httpx.AsyncClient(trust_env=False, timeout=25.0) as hc:
        resp = await hc.post(
            "http://127.0.0.1:11434/api/chat",
            json={
                "model": ollama_model,
                "stream": False,
                "think": False,
                "options": {"temperature": 0.55, "num_predict": 140},
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": proactive_prompt},
                ],
            },
        )
        dt_ms = int((time.monotonic() - t0) * 1000)
        raw = str((resp.json().get("message") or {}).get("content") or "").strip()
        emo, clean_txt = extract_emotion_and_clean(raw)
        return (emo, clean_txt, dt_ms)


async def run_evaluation(args: argparse.Namespace) -> dict[str, Any]:
    ffmpeg_bin = _find_ffmpeg_bin()
    cache_dir = Path(args.cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)

    segments: list[tuple[str, Path, float]] = []
    if args.videos:
        for vp_str in args.videos:
            p = Path(vp_str)
            if p.is_file():
                segments.append((p.stem[:20], p, 3800.0))
    else:
        for label, fname, alt_m in DEFAULT_DRIVING_SEQUENCE:
            p = Path(args.video_dir) / fname
            if p.is_file():
                segments.append((label, p, alt_m))

    if not segments:
        raise FileNotFoundError("未找到待评测的行车视频文件，请检查 --video-dir 或 --videos 参数。")

    step_s = max(2.0, float(args.sample_step))
    extract_tasks: list[tuple[Path, float, Path, str | None]] = []
    frame_schedule: list[dict[str, Any]] = []
    global_t = 0.0

    for seg_idx, (seg_label, vp, alt_m) in enumerate(segments):
        dur = _probe_duration(vp, ffmpeg_bin)
        if dur <= 1.0:
            continue
        t = 1.0
        while t < dur - 0.5:
            out_jpg = cache_dir / f"s{seg_idx:02d}_{vp.stem[:20]}_t{int(round(t)):04d}s.jpg"
            extract_tasks.append((vp, t, out_jpg, ffmpeg_bin))
            frame_schedule.append(
                {
                    "global_t": round(global_t + t, 1),
                    "local_t": round(t, 1),
                    "duration": round(dur, 1),
                    "segment_label": seg_label,
                    "video_name": vp.name,
                    "altitude_m": alt_m,
                    "frame_path": out_jpg,
                }
            )
            t += step_s
        global_t += dur

    print(f"[1/2] 正在使用 ffmpeg 准备 {len(frame_schedule)} 帧实拍时间轴样本 (总行车时长 {global_t / 60.0:.1f} 分钟)...")
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_extract_cached_frame, extract_tasks))

    with tempfile.TemporaryDirectory(prefix="dji_proactive_eval_", ignore_cleanup_errors=True) as tmp_str:
        tmp_dir = Path(tmp_str)
        db_path = tmp_dir / "eval_roadbook.db"
        trips_dir = tmp_dir / "trips"
        tid = "eval_g318_solo"
        ensure_trip(db_path, tid)

        cfg = Settings(ollama_model=args.model)
        router = LLMRouterManager(cfg, store_path=tmp_dir / "routing.json")
        router.update_from_payload(
            {
                "slots": {
                    "scout": {"mode": "local_only", "model": args.model},
                    "offline": {"mode": "local_only", "model": args.model},
                }
            }
        )
        bb = WorldStateBlackboard(
            trip_id=tid,
            trip_day=3,
            current_section="川西折多山爬坡段",
            altitude_m=3600.0,
            cognitive_load="low",
        )
        rig = CameraRigService(trips_dir=trips_dir, slot_mapping={"front": "mock"}, enable_hybrid_uvc=False)
        repo = RoadbookRepository(db_path, active_trip_id=tid)
        recall = MemoryRecallEngine(db_path, tid)
        tl = TimelineService(db_path, tid)

        spoken_events: list[dict[str, Any]] = []
        event_counts: dict[str, int] = {}
        current_item_holder: dict[str, Any] = {}

        async def _on_dispatch(trig_type: str, prio: PriorityTier, prompt: str, _photo: bool) -> None:
            cur = current_item_holder.get("item") or {}
            mono_now = float(current_item_holder.get("mono") or 100.0)
            gk.record_external_proactive(prio, now_mono=mono_now)
            emo, spoken_line, gen_ms = ("happy", "", 0)
            if not args.skip_speech_gen:
                emo, spoken_line, gen_ms = await _synthesize_spoken_reply(args.model, bb, prompt)
            rec = {
                "index": len(spoken_events) + 1,
                "global_t_sec": cur.get("global_t", 0.0),
                "global_mmss": f"{int(cur.get('global_t', 0) // 60):02d}:{int(cur.get('global_t', 0) % 60):02d}",
                "segment": cur.get("segment_label", ""),
                "video_name": cur.get("video_name", ""),
                "video_local_t_sec": cur.get("local_t", 0.0),
                "trigger_type": trig_type,
                "priority": prio,
                "scout_category": scout.last_scout_report.get("scene_category", ""),
                "scout_score": scout.last_scout_report.get("score") or scout.last_scout_report.get("interest_score"),
                "scout_detail": scout.last_scout_report.get("visual_detail") or "",
                "scout_latency_ms": scout.last_scout_report.get("_scout_latency_ms", 0),
                "emotion": emo,
                "spoken_line": spoken_line,
                "speech_gen_ms": gen_ms,
                "unanswered_streak_before": gk.unanswered_p2_streak,
            }
            spoken_events.append(rec)
            print(
                f"\n  🗣️ [{rec['global_mmss']}] ({rec['segment']} t={rec['video_local_t_sec']}s) "
                f"[{prio} {trig_type}] (VLM {rec['scout_latency_ms']}ms + 话术 {gen_ms}ms)\n"
                f"     画面识别: {rec['scout_detail']}\n"
                f"     副驾开口: [{emo}] {spoken_line}"
            )
            # 模拟单人自驾偶尔随口回应（默认每第 2 次搭话车主简单嗯一声回应，验证退避与重置闭环）
            if args.driver_reply_every > 0 and (len(spoken_events) % args.driver_reply_every == 0):
                gk.mark_user_active(now_mono=mono_now + 6.0)
                bb.silence_min = 0.9

        gk = AttentionGatekeeper(cfg, bb, repo, recall, _on_dispatch, timeline_service=tl)
        gk.proactivity_level = args.proactivity
        gk.last_user_active_mono = 10.0

        async def _resolve_local() -> str:
            return args.model

        scout = ManeuverAndVisionScout(
            cfg=cfg,
            blackboard=bb,
            camera_rig=rig,
            llm_router=router,
            timeline_service=tl,
            resolve_local_model=_resolve_local,
            on_proactive_speak=_on_dispatch,
            gatekeeper=gk,
        )

        print(f"[2/2] 开始按真实行车时间轴回放评测 (模型={args.model}, 主动度={args.proactivity})...")
        base_mono = 100.0
        prev_loaded_img: Image.Image | None = None
        smooth_speed = 46.0

        for idx, item in enumerate(frame_schedule):
            fpath: Path = item["frame_path"]
            if not fpath.is_file():
                continue
            img = Image.open(fpath).convert("RGB")
            motion_diff = compute_frame_diff_ratio(prev_loaded_img, img) if prev_loaded_img is not None else 0.2
            prev_loaded_img = img

            # 若连续画面几乎静止 (如垭口靠边停车看雾)，车速按正常靠边减速平滑过渡至 0，避免合成假急刹
            target_speed = 0.0 if (idx > 0 and motion_diff < 0.018) else 46.0
            rig.inject_external_frame("front", img, mark_live=True)
            bb.current_section = item["segment_label"]
            bb.altitude_m = float(item["altitude_m"])

            next_global_t = (
                frame_schedule[idx + 1]["global_t"]
                if (idx + 1) < len(frame_schedule)
                else (item["global_t"] + step_s)
            )
            span_sec = max(1, min(int(round(next_global_t - item["global_t"])), int(step_s) + 2))

            for sub_s in range(span_sec):
                if smooth_speed > target_speed:
                    smooth_speed = max(target_speed, smooth_speed - 4.0)
                elif smooth_speed < target_speed:
                    smooth_speed = min(target_speed, smooth_speed + 5.0)
                bb.speed_kmh = smooth_speed
                mono_now = base_mono + float(item["global_t"]) + float(sub_s)
                bb.silence_min = max(0.0, (mono_now - gk._effective_last_user_mono(mono_now)) / 60.0)
                current_item_holder["item"] = item
                current_item_holder["mono"] = mono_now
                res = await scout.on_telemetry_tick(
                    telemetry={"speed_kmh": smooth_speed, "heading_deg": 275.0},
                    enable_vision_scout=True,
                    proactivity_level=args.proactivity,
                    now_mono=mono_now,
                )
                if res and res.get("event"):
                    ev_name = str(res["event"])
                    event_counts[ev_name] = event_counts.get(ev_name, 0) + 1

        total_min = round(global_t / 60.0, 2)
        summary = {
            "model": args.model,
            "proactivity_level": args.proactivity,
            "total_driving_sec": round(global_t, 1),
            "total_driving_min": total_min,
            "sampled_frames": len(frame_schedule),
            "proactive_chat_count": len(spoken_events),
            "chats_per_10min": round(len(spoken_events) / max(0.1, total_min / 10.0), 2),
            "event_breakdown": event_counts,
            "spoken_timeline": spoken_events,
        }

        print("\n" + "=" * 76)
        print(
            f"✅ 实拍视频回放评测完成：总时长 {total_min} 分钟 | 共主动开口 {len(spoken_events)} 次 "
            f"(平均每 10 分钟 {summary['chats_per_10min']} 次)"
        )
        print(f"📊 内部门控与去重统计: {json.dumps(event_counts, ensure_ascii=False)}")
        print("=" * 76)

        if args.output_json:
            out_p = Path(args.output_json)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"📄 详细时间轴报告已保存至: {out_p}")
        return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="川西/G318 实拍行车视频主动聊天回放调参工具")
    parser.add_argument("--video-dir", default=str(DEFAULT_DJI_DIR), help="实拍 MP4 目录")
    parser.add_argument("--videos", nargs="*", default=[], help="可选：指定一个或多个 MP4 路径")
    parser.add_argument("--model", default="qwen3.5:9b", help="本机 Ollama 视觉/对话模型名 (如 qwen3.5:9b 或 qwen3.5:4b)")
    parser.add_argument("--proactivity", default="standard_buddy", choices=["standard_buddy", "lively_bestie", "quiet_guard"])
    parser.add_argument("--sample-step", type=float, default=5.0, help="视频抽帧步长(秒)")
    parser.add_argument("--driver-reply-every", type=int, default=2, help="模拟车主每 N 次搭话简单回应一次 (0=全程不回话测指数退避)")
    parser.add_argument("--skip-speech-gen", action="store_true", help="仅测视觉触发时机，跳过副驾口语生成")
    parser.add_argument(
        "--cache-dir",
        default=str(
            Path(tempfile.gettempdir()) / "trailmate_dji_eval_frames"
        ),
        help="ffmpeg 抽帧缓存目录",
    )
    parser.add_argument("--output-json", default="", help="输出评测 JSON 路径")
    args = parser.parse_args()
    asyncio.run(run_evaluation(args))


if __name__ == "__main__":
    main()
