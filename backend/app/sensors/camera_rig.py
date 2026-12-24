"""
多视角 UVC 相机阵列与「开口瞬间 0ms 锁帧」(CameraRigService & OnsetLatch)：
- 支持 front (正前挡) / left (左侧窗) / right (右副驾窗) 多视角 MJPG 按需提帧，后台低频采集；
- 主驾开口瞬间 (Silero-VAD speech_start) 0ms 冻结此刻所有视角画面与精确 GPS 海拔坐标至 OnsetLatch，
  彻底解决车速 60km/h 下“等一整句话说完风景已被甩在车后 70 米”的漏拍痛点；
- 支持语义自动选机位（“左边雪山” -> left，“右边江景” -> right，“前面堵车” -> front，“多视角全拍” -> 组图）；
- 未接物理摄像头的槽位自动渲染对应视角的差异化高原雪山/峡谷/草甸牦牛仿真画面，本机已接的真实 USB 摄像头可直接混编实拍！
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from .camera_service import build_gps_exif_bytes

PREVIEW_FPS = 24
VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v"}


async def _read_in_thread(read: Callable[..., Image.Image | None], *args: Any) -> Image.Image | None:
    # 任务切换时先等本次原生读取结束，避免 OpenCV 同时 read 和 release。
    pending = asyncio.create_task(asyncio.to_thread(read, *args))
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        await pending
        raise


def _find_ffmpeg_bin() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    for candidate in (r"D:\Programs\ffmpeg\bin\ffmpeg.exe", r"C:\ffmpeg\bin\ffmpeg.exe"):
        if Path(candidate).is_file():
            return candidate
    return None

LEFT_VIEW_KEYWORDS = ("左边", "左窗", "左侧", "左后", "左手边")
RIGHT_VIEW_KEYWORDS = ("右边", "右窗", "右侧", "副驾窗", "右手边")
FRONT_VIEW_KEYWORDS = ("前面", "正前", "前挡", "前方", "堵车", "路况")
MULTI_VIEW_KEYWORDS = ("多视角", "所有视角", "全景", "组图", "两边", "左右", "全拍")


@dataclass
class OnsetLatchSnapshot:
    latched_mono: float
    captured_at: str
    lat: float
    lng: float
    altitude_m: float
    heading_deg: float
    frames: dict[str, Image.Image]


def resolve_requested_camera_slots(user_text: str, available_slots: list[str] | None = None) -> list[str]:
    """根据车主口语语义自动路由一个或多个拍摄视角。"""
    slots_pool = available_slots or ["front", "left", "right"]
    if any(k in user_text for k in MULTI_VIEW_KEYWORDS):
        return list(slots_pool)

    picked: list[str] = []
    if any(k in user_text for k in LEFT_VIEW_KEYWORDS) and "left" in slots_pool:
        picked.append("left")
    if any(k in user_text for k in RIGHT_VIEW_KEYWORDS) and "right" in slots_pool:
        picked.append("right")
    if any(k in user_text for k in FRONT_VIEW_KEYWORDS) and "front" in slots_pool:
        picked.append("front")

    if picked:
        return picked
    return ["front"] if "front" in slots_pool else [slots_pool[0]]


class CameraRigService:
    ONSET_TTL_SEC = 25.0

    def __init__(
        self,
        trips_dir: Path,
        slot_mapping: dict[str, str] | None = None,
        run_mode: str = "mock_g318",
        enable_hybrid_uvc: bool = True,
    ) -> None:
        self.trips_dir = trips_dir
        self.trips_dir.mkdir(parents=True, exist_ok=True)
        self.slot_mapping = slot_mapping or {"front": "0", "left": "mock", "right": "mock"}
        self.run_mode = run_mode
        self.enable_hybrid_uvc = enable_hybrid_uvc
        self._store_path = self.trips_dir / "camera_slots.json"
        self._probe_cache_devices: list[dict[str, Any]] = []
        self._probe_cache_mono: float = 0.0

        self._latest_frames: dict[str, Image.Image] = {}
        self._published_at: dict[str, float] = {}
        self._live_uvc_slots: set[str] = set()
        self._viewers: dict[str, int] = {}
        self._wake_capture: dict[str, asyncio.Event] = {}
        self._new_frame: dict[str, asyncio.Event] = {}
        self._uvc_tasks: dict[str, asyncio.Task[None]] = {}
        self._video_tasks: dict[str, asyncio.Task[None]] = {}
        self._video_status: dict[str, dict[str, Any]] = {}
        self._onset_latch: OnsetLatchSnapshot | None = None
        self._running = False
        self._tasks: list[asyncio.Task[None]] = []

        self._load_saved_slots()

    @property
    def available_slots(self) -> list[str]:
        return list(self.slot_mapping.keys())

    @property
    def live_uvc_slots(self) -> list[str]:
        return sorted(self._live_uvc_slots)

    @staticmethod
    def _is_video_file_source(src: str) -> bool:
        if not src or src.isdigit() or src.lower() == "mock":
            return False
        p = Path(src)
        return p.suffix.lower() in VIDEO_EXTENSIONS and p.is_file()

    def _publish_frame(self, slot: str, frame: Image.Image) -> None:
        self._latest_frames[slot] = frame
        self._published_at[slot] = time.monotonic()
        event = self._new_frame.pop(slot, None)
        if event:
            event.set()

    def recent_scout_frames(self) -> dict[str, Image.Image]:
        """Read-only references. Publishers replace frames, never modify an existing one."""
        now = time.monotonic()
        return {
            slot: self._latest_frames[slot]
            for slot in ("front", "left", "right")
            if slot in self._live_uvc_slots and slot in self._latest_frames
            and now - self._published_at.get(slot, float("-inf")) <= 3.0
        }

    async def _pace_capture(self, slot: str, started: float) -> None:
        if self._viewers.get(slot):
            await asyncio.sleep(max(0, started + 1 / PREVIEW_FPS - time.monotonic()))
            return
        wake = self._wake_capture.setdefault(slot, asyncio.Event())
        wake.clear()
        try:
            await asyncio.wait_for(wake.wait(), timeout=1.0)
        except asyncio.TimeoutError:
            pass

    def inject_external_frame(self, slot: str, img: Image.Image, mark_live: bool = True) -> None:
        """向指定机位直接注入真实行车帧（供离线实拍回放调参与测试 0ms 驱动）。"""
        if slot not in self.slot_mapping:
            self.slot_mapping[slot] = "injected"
        self._publish_frame(slot, img.convert("RGB"))
        if mark_live:
            self._live_uvc_slots.add(slot)

    def hud_camera_status(self) -> dict[str, list[str]]:
        # 回放和实体摄像头共享实时帧缓存，不能直接用 live_uvc_slots 判断硬件在线。
        replay = set(self._video_status)
        live = self._live_uvc_slots - replay
        expected = set(self._uvc_tasks) - replay
        return {
            "live": sorted(live),
            "offline": sorted(expected - live),
            "replay": sorted(k for k, v in self._video_status.items() if v.get("active")),
        }

    def get_video_replay_status(self) -> dict[str, dict[str, Any]]:
        return {k: dict(v) for k, v in self._video_status.items()}

    async def start(self) -> None:
        self._running = True
        for slot, src in list(self.slot_mapping.items()):
            if src.isdigit() and (self.run_mode == "real" or self.enable_hybrid_uvc):
                self._launch_uvc_slot(slot, int(src))
            elif self._is_video_file_source(src):
                await self.mount_video_source(slot=slot, video_path=src, speed_multiplier=1.0, start_sec=0.0, loop=True)

    def _launch_uvc_slot(self, slot: str, device_index: int) -> None:
        old = self._uvc_tasks.pop(slot, None)
        if old is not None:
            old.cancel()
        self._uvc_tasks[slot] = asyncio.create_task(self._uvc_slot_loop(slot, device_index))

    def _load_saved_slots(self) -> None:
        """加载设置面板保存的机位摄像头映射（重启后保持用户选择）。"""
        try:
            if not self._store_path.is_file():
                return
            saved = json.loads(self._store_path.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                return
            for slot, src in saved.items():
                k = str(slot).strip().lower()
                v = str(src).strip()
                if not k or not v:
                    continue
                if v.isdigit() or v.lower() == "mock" or self._is_video_file_source(v):
                    self.slot_mapping[k] = "mock" if v.lower() == "mock" else v
        except Exception:
            pass

    def _save_slots(self) -> None:
        try:
            self._store_path.parent.mkdir(parents=True, exist_ok=True)
            self._store_path.write_text(
                json.dumps(self.slot_mapping, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def get_slots_status(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for slot, src in self.slot_mapping.items():
            src_s = str(src)
            if src_s.isdigit():
                mode = "uvc"
            elif self._is_video_file_source(src_s):
                mode = "video"
            else:
                mode = "mock"
            out[slot] = {
                "source": src_s,
                "mode": mode,
                "live": slot in self._live_uvc_slots,
            }
        return out

    @staticmethod
    def _probe_devices_subprocess(exclude: set[int], max_devices: int = 6) -> list[dict[str, Any]]:
        """在独立子进程中探测摄像头索引，避免个别驱动在 OpenCV 打开设备时崩溃拖垮主服务。"""
        script = r"""
import json, os, sys
exclude = set(json.loads(sys.argv[1]))
max_dev = int(sys.argv[2])
try:
    import cv2
except Exception:
    sys.exit(0)
backend = getattr(cv2, "CAP_DSHOW", None) if os.name == "nt" else None
for idx in range(max_dev):
    if idx in exclude:
        continue
    cap = None
    rec = {"index": str(idx), "label": f"\u6444\u50cf\u5934 #{idx}", "available": False, "in_use": False, "resolution": ""}
    try:
        cap = cv2.VideoCapture(idx, backend) if backend is not None else cv2.VideoCapture(idx)
        if cap is not None and cap.isOpened():
            rec["available"] = True
            ok, frame = cap.read()
            if ok and frame is not None:
                rec["resolution"] = f"{frame.shape[1]}\u00d7{frame.shape[0]}"
    except Exception:
        pass
    finally:
        try:
            if cap is not None:
                cap.release()
        except Exception:
            pass
    print(json.dumps(rec, ensure_ascii=False), flush=True)
"""
        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(
                [sys.executable, "-X", "utf8", "-c", script, json.dumps(sorted(exclude)), str(max_devices)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=12,
                check=False,
                **kwargs,
            )
        except Exception:
            return []
        out: list[dict[str, Any]] = []
        for line in (proc.stdout or "").splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
        return out

    def _probe_camera_devices_sync(self, max_devices: int = 6) -> list[dict[str, Any]]:
        """探测主机直连的 UVC/内置摄像头索引（0..N），供设置面板选择机位摄像头。"""
        configured_by_index: dict[int, str] = {}
        for slot, src in self.slot_mapping.items():
            s = str(src)
            if s.isdigit():
                configured_by_index[int(s)] = slot
        probed = {
            int(d["index"]): d
            for d in self._probe_devices_subprocess(set(configured_by_index.keys()), max_devices)
            if str(d.get("index", "")).isdigit()
        }
        results: list[dict[str, Any]] = []
        for idx in range(max_devices):
            in_use_slot = configured_by_index.get(idx)
            if idx in probed:
                info = dict(probed[idx])
                info.setdefault("in_use", False)
                results.append(info)
            elif in_use_slot is not None:
                live = in_use_slot in self._live_uvc_slots
                results.append(
                    {
                        "index": str(idx),
                        "label": f"摄像头 #{idx}（{'当前机位使用中' if live else '当前机位已配置'}）",
                        "available": True,
                        "in_use": live,
                        "resolution": "",
                    }
                )
            else:
                results.append(
                    {
                        "index": str(idx),
                        "label": f"摄像头 #{idx}",
                        "available": False,
                        "in_use": False,
                        "resolution": "",
                    }
                )
        return results

    async def list_camera_devices(self, force_refresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if force_refresh or (not self._probe_cache_devices and self._probe_cache_mono <= 0.0) or (now - self._probe_cache_mono) > 15.0:
            self._probe_cache_devices = await asyncio.to_thread(self._probe_camera_devices_sync)
            self._probe_cache_mono = now
        return {
            "slots": self.get_slots_status(),
            "devices": self._probe_cache_devices,
            "live_uvc_slots": self.live_uvc_slots,
        }

    async def set_slot_source(self, slot: str, source: str) -> dict[str, Any]:
        """在设置面板切换某机位的物理摄像头索引 / 仿真画面 / 视频文件源，立即热生效并持久化。"""
        slot_k = (slot or "").strip().lower()
        if not slot_k:
            return {"ok": False, "error": "missing_slot"}
        source_s = (source or "").strip()
        if not source_s:
            return {"ok": False, "error": "missing_source"}
        if source_s.lower() == "mock":
            source_s = "mock"
        elif source_s.isdigit():
            pass
        elif self._is_video_file_source(source_s):
            pass
        else:
            return {"ok": False, "error": "invalid_source"}

        if source_s.isdigit():
            in_use_other = any(
                str(v) == source_s and k != slot_k for k, v in self.slot_mapping.items()
            )
            if in_use_other:
                return {"ok": False, "error": "device_already_assigned"}

        old_task = self._uvc_tasks.pop(slot_k, None)
        if old_task is not None:
            old_task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(old_task), timeout=1.5)
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
        await self.unmount_video_source(slot_k)
        self.slot_mapping[slot_k] = source_s
        self._latest_frames.pop(slot_k, None)

        if source_s.isdigit():
            if self.run_mode == "real" or self.enable_hybrid_uvc:
                self._launch_uvc_slot(slot_k, int(source_s))
        elif self._is_video_file_source(source_s):
            res = await self.mount_video_source(
                slot=slot_k, video_path=source_s, speed_multiplier=1.0, start_sec=0.0, loop=True
            )
            if not res.get("ok"):
                return res

        self._save_slots()
        self._probe_cache_mono = 0.0
        self._probe_cache_devices = []
        return {
            "ok": True,
            "slot": slot_k,
            "source": source_s,
            **await self.list_camera_devices(),
        }

    async def stop(self) -> None:
        self._running = False
        for t in self._tasks:
            t.cancel()
        self._tasks.clear()
        for ut in self._uvc_tasks.values():
            ut.cancel()
        self._uvc_tasks.clear()
        for vt in self._video_tasks.values():
            vt.cancel()
        self._video_tasks.clear()
        self._video_status.clear()

    @staticmethod
    def _probe_video_duration_sync(video_path: Path) -> float:
        try:
            import cv2  # type: ignore

            cap = cv2.VideoCapture(str(video_path))
            if not cap or not cap.isOpened():
                return 0.0
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
            frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)
            cap.release()
            return round(frames / fps, 2) if fps > 0 and frames > 0 else 0.0
        except Exception:
            return 0.0

    @staticmethod
    def _decode_video_frame_at_sync(video_path: Path, t_sec: float, ffmpeg_bin: str | None) -> Image.Image | None:
        if ffmpeg_bin:
            cmd = [
                ffmpeg_bin,
                "-loglevel",
                "error",
                "-ss",
                f"{max(0.0, t_sec):.2f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-vf",
                "scale=1280:-1",
                "-f",
                "image2pipe",
                "-vcodec",
                "mjpeg",
                "-q:v",
                "4",
                "-",
            ]
            res = subprocess.run(cmd, capture_output=True, check=False, timeout=8)
            if res.returncode == 0 and res.stdout:
                return Image.open(io.BytesIO(res.stdout)).convert("RGB")

        try:
            import cv2  # type: ignore

            cap = cv2.VideoCapture(str(video_path))
            if not cap or not cap.isOpened():
                return None
            if t_sec > 0:
                cap.set(cv2.CAP_PROP_POS_MSEC, t_sec * 1000.0)
            ok, frame = cap.read()
            cap.release()
            if not ok or frame is None:
                return None
            h, w = frame.shape[:2]
            if w > 1280:
                new_h = max(180, int(h * (1280.0 / w)))
                frame = cv2.resize(frame, (1280, new_h))
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            return Image.fromarray(rgb)
        except Exception:
            return None

    async def unmount_video_source(self, slot: str = "front") -> dict[str, Any]:
        old_task = self._video_tasks.pop(slot, None)
        if old_task is not None:
            old_task.cancel()
        self._video_status.pop(slot, None)
        self._live_uvc_slots.discard(slot)
        self._latest_frames.pop(slot, None)
        return {"ok": True, "slot": slot, "active": False}

    async def mount_video_source(
        self,
        slot: str = "front",
        video_path: str = "",
        speed_multiplier: float = 1.0,
        start_sec: float = 0.0,
        loop: bool = True,
    ) -> dict[str, Any]:
        """动态挂载真实行车记录仪/运动相机 `.mp4` 视频作为指定机位实时画面源（支持倍速仿真回放）。"""
        clean_path = video_path.strip()
        if not clean_path:
            return await self.unmount_video_source(slot)

        vp = Path(clean_path)
        if not vp.is_file():
            return {"ok": False, "error": f"video_not_found:{clean_path}"}

        await self.unmount_video_source(slot)
        if slot not in self.slot_mapping:
            self.slot_mapping[slot] = str(vp)

        ffmpeg_bin = _find_ffmpeg_bin()
        duration_sec = await asyncio.to_thread(self._probe_video_duration_sync, vp)
        init_t = max(0.0, min(start_sec, max(0.0, duration_sec - 0.5)) if duration_sec > 0 else start_sec)
        first_frame = await asyncio.to_thread(self._decode_video_frame_at_sync, vp, init_t, ffmpeg_bin)
        if first_frame is None:
            return {"ok": False, "error": f"video_decode_failed:{vp.name}"}

        spd = max(0.25, min(16.0, float(speed_multiplier or 1.0)))
        self._publish_frame(slot, first_frame)
        self._live_uvc_slots.add(slot)
        self._video_status[slot] = {
            "slot": slot,
            "video_path": str(vp),
            "video_name": vp.name,
            "current_sec": round(init_t, 1),
            "duration_sec": duration_sec,
            "speed_multiplier": spd,
            "loop": bool(loop),
            "active": True,
        }
        task = asyncio.create_task(
            self._video_slot_loop(
                slot=slot,
                video_path=vp,
                duration_sec=duration_sec,
                start_sec=init_t,
                speed_multiplier=spd,
                loop=loop,
                ffmpeg_bin=ffmpeg_bin,
            )
        )
        self._video_tasks[slot] = task
        return {"ok": True, **self._video_status[slot]}

    async def _video_slot_loop(
        self,
        slot: str,
        video_path: Path,
        duration_sec: float,
        start_sec: float,
        speed_multiplier: float,
        loop: bool,
        ffmpeg_bin: str | None,
    ) -> None:
        anchor_mono = time.monotonic()
        # 预览时顺序解码，不为每一帧启动 ffmpeg 进程。
        reader = None
        next_frame = 0

        def read_video(t: float, preview: bool) -> Image.Image | None:
            nonlocal reader, next_frame
            if preview:
                import cv2

                if reader is None:
                    reader = cv2.VideoCapture(str(video_path))
                    next_frame = 0
                if reader.isOpened():
                    target = int(t * (reader.get(cv2.CAP_PROP_FPS) or 25))
                    if target == next_frame - 1:
                        return None
                    if target < next_frame or target - next_frame > 10:
                        reader.set(cv2.CAP_PROP_POS_FRAMES, target)
                    else:
                        for _ in range(target - next_frame):
                            reader.grab()
                    ok, bgr = reader.read()
                    next_frame = target + 1
                    if ok:
                        h, w = bgr.shape[:2]
                        if w > 1280:
                            bgr = cv2.resize(bgr, (1280, int(h * 1280 / w)))
                        return Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            elif reader is not None:
                reader.release()
                reader = None
            return self._decode_video_frame_at_sync(video_path, t, ffmpeg_bin)

        try:
            while True:
                started = time.monotonic()
                elapsed = (time.monotonic() - anchor_mono) * speed_multiplier
                cur_t = start_sec + elapsed
                if duration_sec > 1.0 and cur_t >= (duration_sec - 0.4):
                    if loop:
                        start_sec = 0.0
                        anchor_mono = time.monotonic()
                        cur_t = 0.0
                    else:
                        if slot in self._video_status:
                            self._video_status[slot]["active"] = False
                        break
                frame = await _read_in_thread(read_video, cur_t, bool(self._viewers.get(slot)))
                if frame is not None:
                    self._publish_frame(slot, frame)
                    self._live_uvc_slots.add(slot)
                    if slot in self._video_status:
                        self._video_status[slot]["current_sec"] = round(cur_t, 1)
                await self._pace_capture(slot, started)
        except asyncio.CancelledError:
            raise
        except Exception:
            if slot in self._video_status:
                self._video_status[slot]["active"] = False
        finally:
            if reader is not None:
                await asyncio.to_thread(reader.release)

    async def _uvc_slot_loop(self, slot: str, device_index: int) -> None:
        """单路 UVC 按预览需求切换采集频率，支持颠簸掉线 5 秒自动热重连。"""
        cap: Any = None
        try:
            import cv2  # type: ignore

            def _open_cam() -> Any:
                c = cv2.VideoCapture(device_index)
                if not c or not c.isOpened():
                    return None
                c.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
                c.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
                c.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
                return c

            def read_frame() -> Image.Image | None:
                ok, bgr = cap.read()
                if not ok or bgr is None:
                    return None
                return Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))

            fail_streak = 0
            while self._running:
                # Replay owns both the frame and the live flag, including while
                # an earlier hardware open/read finishes on the worker thread.
                if slot in self._video_status:
                    await asyncio.sleep(0.25)
                    continue
                if cap is None:
                    cap = await asyncio.to_thread(_open_cam)
                    if slot in self._video_status:
                        continue
                    if cap is None:
                        self._live_uvc_slots.discard(slot)
                        await asyncio.sleep(5.0)
                        continue
                    fail_streak = 0

                started = time.monotonic()
                frame = await _read_in_thread(read_frame)
                if slot in self._video_status:
                    continue
                if frame is not None:
                    fail_streak = 0
                    self._live_uvc_slots.add(slot)
                    self._publish_frame(slot, frame)
                    await self._pace_capture(slot, started)
                else:
                    fail_streak += 1
                    if fail_streak >= 3:
                        self._live_uvc_slots.discard(slot)
                        try:
                            await asyncio.to_thread(cap.release)
                        except Exception:
                            pass
                        cap = None
                        await asyncio.sleep(5.0)
                    else:
                        await asyncio.sleep(1.0)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        finally:
            # 仅当本任务仍是该机位当前注册任务时才清实时标记，避免旧任务取消时误清新机位状态
            if slot not in self._video_status and self._uvc_tasks.get(slot) in (None, asyncio.current_task()):
                self._live_uvc_slots.discard(slot)
            if cap is not None:
                try:
                    await asyncio.to_thread(cap.release)
                except Exception:
                    pass

    def latch_on_speech_start(
        self,
        lat: float,
        lng: float,
        altitude_m: float,
        heading_deg: float = 0.0,
        milestone_name: str = "G318",
        now_mono: float | None = None,
    ) -> OnsetLatchSnapshot:
        """
        主驾从沉默中开口说话瞬间 (t=0ms) 立即锁定此刻坐标海拔与所有视角画面！
        """
        mono = now_mono if now_mono is not None else time.monotonic()
        captured_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        frozen: dict[str, Image.Image] = {}
        for slot in self.available_slots:
            if slot in self._latest_frames:
                frozen[slot] = self._latest_frames[slot].copy()
            else:
                frozen[slot] = self._render_slot_mock_view(slot, milestone_name, altitude_m, lat, lng)

        self._onset_latch = OnsetLatchSnapshot(
            latched_mono=mono,
            captured_at=captured_iso,
            lat=lat,
            lng=lng,
            altitude_m=altitude_m,
            heading_deg=heading_deg,
            frames=frozen,
        )
        return self._onset_latch

    def clear_onset_latch(self) -> None:
        self._onset_latch = None

    def _render_slot_mock_view(
        self,
        slot: str,
        milestone_name: str,
        altitude_m: float,
        lat: float,
        lng: float,
        scene_variant: str = "",
    ) -> Image.Image:
        """按机位槽位与可选路况场景（慢车压速/超车开阔/路边牦牛/绝美雪山）生成自驾仿真画面。"""
        w, h = 1280, 720
        img = Image.new("RGB", (w, h), (14, 24, 46))
        draw = ImageDraw.Draw(img)

        if slot == "left":
            # 左窗视角：近距离日照金山冰川陡壁与峡谷深渊
            for y in range(0, 470, 4):
                c = (min(255, int(26 + y * 0.16)), min(255, int(34 + y * 0.18)), min(255, int(72 + y * 0.28)))
                draw.rectangle([(0, y), (w, y + 4)], fill=c)
            draw.polygon([(0, 470), (190, 140), (460, 320), (760, 120), (1060, 310), (1280, 195), (1280, 470)], fill=(236, 241, 250))
            draw.polygon([(190, 140), (315, 232), (160, 245)], fill=(255, 196, 112))
            draw.polygon([(760, 120), (915, 228), (710, 248)], fill=(255, 184, 98))
            draw.rectangle([(0, 470), (w, h)], fill=(34, 46, 56))
        elif slot == "right":
            # 右副驾窗视角：高原草甸、五彩风马经幡与雪山远景
            for y in range(0, 430, 4):
                c = (min(255, int(14 + y * 0.11)), min(255, int(42 + y * 0.23)), min(255, int(88 + y * 0.34)))
                draw.rectangle([(0, y), (w, y + 4)], fill=c)
            draw.polygon([(0, 430), (310, 240), (620, 360), (940, 205), (1280, 380), (1280, 430)], fill=(224, 236, 248))
            draw.rectangle([(0, 430), (w, h)], fill=(54, 62, 48))
            draw.line([(80, 260), (1180, 370)], fill=(248, 113, 113), width=4)
            draw.line([(80, 290), (1180, 395)], fill=(250, 204, 21), width=4)
            draw.line([(80, 320), (1180, 420)], fill=(56, 189, 248), width=4)
        else:
            # 正前挡主视角：公路延伸线 + 可选交通/风景态势
            sky_boost = 28 if scene_variant in ("clear_open_road", "scenic_golden_peak") else 0
            for y in range(0, 440, 4):
                c = (
                    min(255, int(18 + sky_boost + y * 0.13)),
                    min(255, int(36 + sky_boost // 2 + y * 0.22)),
                    min(255, int(78 + sky_boost + y * 0.34)),
                )
                draw.rectangle([(0, y), (w, y + 4)], fill=c)
            draw.polygon(
                [(0, 440), (220, 250), (430, 390), (680, 165), (930, 360), (1120, 210), (1280, 390), (1280, 440)],
                fill=(232, 239, 250),
            )
            draw.polygon([(680, 165), (810, 272), (645, 290)], fill=(255, 204, 128))
            draw.rectangle([(0, 440), (w, h)], fill=(44, 54, 48))
            # 双车道柏油公路
            draw.polygon([(490, 440), (790, 440), (1180, h), (100, h)], fill=(60, 66, 76))
            for dash_y in range(455, h, 48):
                draw.line([(640, dash_y), (640, min(h, dash_y + 26))], fill=(242, 198, 72), width=6)

            if scene_variant == "slow_truck_ahead":
                # 本车道正前方近距离慢速重型厢式大货车尾部阻挡视线
                draw.rectangle([(545, 355), (875, 605)], fill=(38, 86, 158), outline=(220, 232, 248), width=4)
                draw.rectangle([(560, 372), (860, 545)], fill=(52, 108, 186))
                # 红白反光条与刹车尾灯、轮胎
                for rx in range(555, 865, 36):
                    stripe_c = (239, 68, 68) if ((rx // 36) % 2 == 0) else (248, 250, 252)
                    draw.rectangle([(rx, 558), (rx + 18, 570)], fill=stripe_c)
                draw.rectangle([(555, 576), (605, 596)], fill=(248, 55, 55))
                draw.rectangle([(815, 576), (865, 596)], fill=(248, 55, 55))
                draw.rectangle([(678, 575), (742, 597)], fill=(245, 198, 42))
                draw.rectangle([(565, 605), (618, 658)], fill=(22, 24, 28))
                draw.rectangle([(802, 605), (855, 658)], fill=(22, 24, 28))
                draw.text((625, 452), "HEAVY CARGO TRUCK", fill=(241, 245, 249))
            elif scene_variant == "clear_open_road":
                # 超车完成后：本车道正前方视野完全开阔畅通，无任何遮挡车辆，远处阳光大道延伸
                draw.ellipse([(980, 70), (1090, 180)], fill=(255, 232, 156))
                draw.line([(120, h), (495, 440)], fill=(226, 232, 240), width=4)
                draw.line([(1160, h), (785, 440)], fill=(226, 232, 240), width=4)
            elif scene_variant == "brake_hazard_herd":
                # 急刹场景：前方公路右侧一群高原黑牦牛靠近车道边缘横穿
                for bx, by in ((710, 520), (795, 545), (890, 530), (635, 535)):
                    draw.ellipse([(bx, by), (bx + 74, by + 44)], fill=(28, 25, 24))
                    draw.ellipse([(bx - 16, by + 6), (bx + 12, by + 30)], fill=(20, 18, 18))
                    draw.line([(bx + 12, by + 40), (bx + 12, by + 62)], fill=(22, 20, 20), width=5)
                    draw.line([(bx + 58, by + 40), (bx + 58, by + 62)], fill=(22, 20, 20), width=5)
                # 路侧黄色注意动物警示牌
                draw.polygon([(980, 420), (1035, 510), (925, 510)], fill=(250, 204, 21), outline=(20, 20, 20))
            elif scene_variant == "scenic_golden_peak":
                # 视觉巡检高趣味度场景：日照金山 + 彩虹弧光 + 湖面倒影
                draw.arc([(160, 95), (1120, 620)], start=195, end=345, fill=(248, 113, 113), width=6)
                draw.arc([(170, 105), (1110, 610)], start=195, end=345, fill=(250, 204, 21), width=6)
                draw.arc([(180, 115), (1100, 600)], start=195, end=345, fill=(56, 189, 248), width=6)
                draw.polygon([(40, 480), (430, 480), (350, 650), (0, 650)], fill=(38, 138, 198))

        stamp = f"ROADTRIP [{slot.upper()}] CAM | ALT {int(altitude_m)}m | {lat:.4f}N {lng:.4f}E"
        draw.rectangle([(28, 28), (780, 82)], fill=(9, 13, 22))
        draw.text((44, 46), stamp, fill=(45, 212, 191))
        return img

    async def grab_raw_frame(
        self,
        slot: str = "front",
        lat: float = 30.0,
        lng: float = 101.8,
        altitude_m: float = 2500.0,
        milestone_name: str = "自驾沿线",
        scene_variant: str = "",
    ) -> tuple[Image.Image, bool]:
        """
        轻量直接读取指定机位当前帧（不清空开口锁帧、不生成手账胶囊）：
        供后台静默延时拍照归档 (TimelapseArchiver) 与视觉观察哨 (VisionScout) 零开销调用。
        """
        target_slot = slot if slot in self.slot_mapping else "front"
        if not scene_variant and target_slot in self._latest_frames:
            return (self._latest_frames[target_slot].copy(), target_slot in self._live_uvc_slots)
        img = await asyncio.to_thread(
            self._render_slot_mock_view,
            target_slot,
            milestone_name,
            altitude_m,
            lat,
            lng,
            scene_variant,
        )
        return (img, False)

    async def preview_stream(self, slot: str, **params: Any) -> AsyncIterator[bytes]:
        """每个订阅者只取最新帧，慢连接跳过中间帧，不排队。"""
        self._viewers[slot] = self._viewers.get(slot, 0) + 1
        if slot in self._wake_capture:
            self._wake_capture[slot].set()
        try:
            while slot in self.slot_mapping:
                event = self._new_frame.setdefault(slot, asyncio.Event())
                mock = self.slot_mapping[slot] == "mock" and slot not in self._video_status
                if not mock and slot not in self._live_uvc_slots:
                    return
                if slot in self._video_status and not self._video_status[slot].get("active"):
                    return
                data, _ = await self.preview_jpeg(slot=slot, **params)
                if not data:
                    return
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                       + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
                if mock:
                    # 仿真底图是静态插画，不重复编码相同的高频帧。
                    await asyncio.sleep(1)
                else:
                    try:
                        await asyncio.wait_for(event.wait(), timeout=3)
                    except asyncio.TimeoutError:
                        return
        finally:
            self._viewers[slot] -= 1
            if not self._viewers[slot]:
                del self._viewers[slot]

    async def preview_jpeg(
        self,
        slot: str = "front",
        lat: float = 30.0,
        lng: float = 101.8,
        altitude_m: float = 2500.0,
        milestone_name: str = "自驾沿线",
        max_width: int = 480,
        quality: int = 68,
    ) -> tuple[bytes | None, bool]:
        """设置面板轻量预览帧：不落盘、不广播、不触发手账胶囊；物理机位尚未出帧时返回 (None, False)。"""
        slot_k = slot if slot in self.slot_mapping else "front"
        src = str(self.slot_mapping.get(slot_k, "mock"))
        is_mock = not src.isdigit() and not self._is_video_file_source(src)
        frame = self._latest_frames.get(slot_k)
        is_live = slot_k in self._live_uvc_slots
        if frame is None:
            if not is_mock:
                return None, False
            frame = await asyncio.to_thread(
                self._render_slot_mock_view, slot_k, milestone_name, altitude_m, lat, lng, ""
            )
        img_ref = frame

        def _encode() -> bytes:
            im = img_ref.copy()
            if im.width > max_width:
                im = im.resize((max_width, max(1, int(im.height * max_width / im.width))), Image.BILINEAR)
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=quality)
            return buf.getvalue()

        data = await asyncio.to_thread(_encode)
        return data, is_live

    async def capture_views(
        self,
        slots: list[str] | None,
        lat: float,
        lng: float,
        altitude_m: float,
        milestone_name: str = "G318",
        trip_day: int = 1,
        prefer_onset_latch: bool = True,
        now_mono: float | None = None,
    ) -> list[dict[str, Any]]:
        """
        抓拍一个或多个指定视角画面，优先采用 VAD 开口瞬间 (t=0ms) 预锁定的黄金机位帧与坐标！
        """
        target_slots = [s for s in (slots or ["front"]) if s in self.slot_mapping] or ["front"]
        mono = now_mono if now_mono is not None else time.monotonic()

        latch = self._onset_latch
        use_latch = (
            prefer_onset_latch
            and latch is not None
            and (mono - latch.latched_mono) <= self.ONSET_TTL_SEC
        )

        eff_lat = latch.lat if use_latch and latch else lat
        eff_lng = latch.lng if use_latch and latch else lng
        eff_alt = latch.altitude_m if use_latch and latch else altitude_m
        captured_iso = latch.captured_at if use_latch and latch else datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

        safe_name = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", milestone_name).strip("_") or "G318"
        ts_file = time.strftime("%Y%m%d_%H%M%S")
        exif_bytes = build_gps_exif_bytes(eff_lat, eff_lng, eff_alt)

        results: list[dict[str, Any]] = []
        for slot in target_slots:
            if use_latch and latch and slot in latch.frames:
                img = latch.frames[slot].copy()
            elif slot in self._latest_frames:
                img = self._latest_frames[slot].copy()
            else:
                img = await asyncio.to_thread(self._render_slot_mock_view, slot, milestone_name, eff_alt, eff_lat, eff_lng)

            filename = f"{ts_file}_D{int(trip_day)}_{int(round(eff_alt))}m_{safe_name}_{slot}.jpg"
            save_path = self.trips_dir / filename
            await asyncio.to_thread(img.save, save_path, "JPEG", quality=90, exif=exif_bytes)

            thumb = img.copy()
            thumb.thumbnail((1280, 720))
            buf = io.BytesIO()
            thumb.save(buf, format="JPEG", quality=75)
            b64_jpeg = base64.b64encode(buf.getvalue()).decode("ascii")

            results.append(
                {
                    "camera_slot": slot,
                    "captured_at": captured_iso,
                    "used_onset_latch": bool(use_latch),
                    "is_live_uvc": slot in self._live_uvc_slots,
                    "filename": filename,
                    "saved_path": str(save_path),
                    "size_kb": round(len(buf.getvalue()) / 1024.0, 1),
                    "data_url": f"data:image/jpeg;base64,{b64_jpeg}",
                    "base64_jpeg": b64_jpeg,
                    "altitude_m": round(eff_alt, 1),
                    "lat": eff_lat,
                    "lng": eff_lng,
                    "milestone_name": milestone_name,
                }
            )

        if use_latch:
            self._onset_latch = None

        return results
