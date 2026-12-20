"""
第一档通用自驾增强服务模块 (Expense & Range Ledger + FFmpeg HUD Timelapse Reel + External Photo Geo-Alignment)：
1. ExpenseAndRangeService：
   - 语音/触屏随口记账（油电补能 / 路桥停车 / 餐饮美食 / 酒店住宿 / 门票娱乐 / 其他支出）；
   - 动态剩余续航里程追踪（基于锚点已行驶里程自动扣减实时续航）与无人区补能防抛锚预警计算；
2. TimelapseReelAndImportService：
   - 本地 FFmpeg H.264 (`image2pipe` + `yuv420p` + `+faststart`，`cv2.VideoWriter` 兜底) 一键合成带 OLED 遥测 HUD 水印（海拔/车速/地标/进度条）的 720p MP4 行车延时大片；
   - 手机 / 大疆运动相机 / 微单外部照片批量导入：自动解析 EXIF 拍摄时间与 GPS；对无 GPS 的相机大片，按时间戳自动匹配黑匣子 `telemetry_logs` 卫星轨迹反填经纬度与海拔，并一键对齐至每日事件时间轴与手账胶囊。
"""

from __future__ import annotations

import asyncio
import datetime as dt
import io
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

from ..memory.trip_state import connect_memory_db, ensure_trip
from ..memory.timeline_service import _make_thumb_data_url
from ..sensors.camera_service import build_gps_exif_bytes
from .repository import haversine_km

EXPENSE_CATEGORIES: dict[str, dict[str, str]] = {
    "fuel_energy": {"label": "油电补能", "badge": "⛽ 油电补能", "color": "#22d3ee"},
    "toll": {"label": "路桥停车", "badge": "🛣️ 路桥停车", "color": "#a78bfa"},
    "food": {"label": "餐饮美食", "badge": "🍜 餐饮美食", "color": "#fbbf24"},
    "lodging": {"label": "酒店住宿", "badge": "🏨 酒店住宿", "color": "#34d399"},
    "ticket": {"label": "门票娱乐", "badge": "🎫 门票娱乐", "color": "#f472b6"},
    "other": {"label": "其他支出", "badge": "🛍️ 其他支出", "color": "#94a3b8"},
}


def normalize_expense_category(raw_category: str, title_or_note: str = "") -> str:
    raw = (raw_category or "").strip().lower()
    if raw in EXPENSE_CATEGORIES:
        return raw
    probe = f"{raw} {title_or_note}".lower()
    if any(k in probe for k in ("油", "电", "充", "fuel", "gas", "charge", "92", "95", "98", "柴油", "补能")):
        return "fuel_energy"
    if any(k in probe for k in ("过路", "高速", "停车", "路桥", "etc", "toll", "park")):
        return "toll"
    if any(k in probe for k in ("饭", "餐", "面", "菜", "火锅", "咖啡", "水", "零食", "早饭", "午饭", "晚饭", "宵夜", "food")):
        return "food"
    if any(k in probe for k in ("酒店", "宾馆", "民宿", "客栈", "住宿", "房费", "hotel", "lodging")):
        return "lodging"
    if any(k in probe for k in ("门票", "景区", "索道", "观光车", "娱乐", "ticket")):
        return "ticket"
    return "other"


class ExpenseAndRangeService:
    """旅途随口记账本与车辆动态剩余续航防抛锚计算服务。"""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def compute_trip_kinematics(self, trip_id: str) -> tuple[float, float]:
        """计算当前旅程累计实测行驶里程 (km) 与累计净海拔爬升 (m)，供山区/高原动态能耗折算。"""
        with connect_memory_db(self.db_path) as conn:
            real_cnt_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM telemetry_logs WHERE trip_id = ? AND is_simulated = 0",
                (trip_id,),
            ).fetchone()
            only_real = bool(real_cnt_row and int(real_cnt_row["cnt"] or 0) > 0)
            sql = (
                "SELECT lat, lng, altitude_m FROM telemetry_logs WHERE trip_id = ? AND is_simulated = 0 ORDER BY id ASC"
                if only_real
                else "SELECT lat, lng, altitude_m FROM telemetry_logs WHERE trip_id = ? ORDER BY id ASC"
            )
            rows = conn.execute(sql, (trip_id,)).fetchall()
        driven = 0.0
        climb_m = 0.0
        prev_alt: float | None = None
        for i, r in enumerate(rows):
            alt = float(r["altitude_m"] or 0.0)
            if alt > 0:
                if prev_alt is not None:
                    d_alt = alt - prev_alt
                    if 2.0 <= d_alt <= 1800.0:
                        climb_m += d_alt
                prev_alt = alt
            if i >= 1:
                seg = haversine_km(
                    float(rows[i - 1]["lat"]),
                    float(rows[i - 1]["lng"]),
                    float(r["lat"]),
                    float(r["lng"]),
                )
                if 0.002 <= seg <= 80.0:
                    driven += seg
        return (round(driven, 2), round(climb_m, 1))

    def compute_trip_driven_km(self, trip_id: str) -> float:
        return self.compute_trip_kinematics(trip_id)[0]

    def update_remaining_range(
        self,
        trip_id: str,
        remaining_range_km: float,
        current_driven_km: float | None = None,
        full_range_km: float | None = None,
    ) -> dict[str, Any]:
        ensure_trip(self.db_path, trip_id)
        kin_km, kin_climb_m = self.compute_trip_kinematics(trip_id)
        driven = float(current_driven_km) if current_driven_km is not None else kin_km
        rem = max(0.0, round(float(remaining_range_km or 0.0), 1))
        with connect_memory_db(self.db_path) as conn:
            row = conn.execute(
                "SELECT fuel_tank_full_range_km FROM trip_meta WHERE trip_id = ?",
                (trip_id,),
            ).fetchone()
            cur_full = float(row["fuel_tank_full_range_km"] or 600.0) if row else 600.0
            new_full = float(full_range_km) if (full_range_km and full_range_km > 0) else max(cur_full, rem, 300.0)
            conn.execute(
                """
                UPDATE trip_meta
                SET estimated_range_km = ?,
                    range_anchor_driven_km = ?,
                    range_anchor_elevation_gain_m = ?,
                    fuel_tank_full_range_km = ?,
                    updated_at = datetime('now', 'localtime')
                WHERE trip_id = ?
                """,
                (rem, round(driven, 2), round(kin_climb_m, 1), round(new_full, 1), trip_id),
            )
            conn.commit()
        return self.get_ledger_and_range_summary(trip_id, current_driven_km=driven)["range_status"]

    def record_entry(
        self,
        trip_id: str,
        trip_day: int,
        category: str,
        amount_cny: float,
        title: str,
        note: str = "",
        location_name: str = "",
        lat: float = 0.0,
        lng: float = 0.0,
        remaining_range_km: float | None = None,
        current_driven_km: float | None = None,
    ) -> dict[str, Any]:
        ensure_trip(self.db_path, trip_id)
        driven = float(current_driven_km) if current_driven_km is not None else self.compute_trip_driven_km(trip_id)
        cat = normalize_expense_category(category, f"{title} {note}")
        amt = max(0.0, round(float(amount_cny or 0.0), 2))
        rem_val = max(0.0, round(float(remaining_range_km or 0.0), 1)) if remaining_range_km is not None else 0.0

        clean_title = (title or "").strip()
        if not clean_title:
            if rem_val > 0 and amt <= 0:
                clean_title = f"更新表显续航 {int(round(rem_val))}km"
            else:
                clean_title = EXPENSE_CATEGORIES[cat]["label"]

        if rem_val > 0:
            self.update_remaining_range(trip_id, rem_val, current_driven_km=driven)

        expense_row: dict[str, Any] | None = None
        if amt > 0 or rem_val > 0:
            with connect_memory_db(self.db_path) as conn:
                cur = conn.execute(
                    """
                    INSERT INTO trip_expenses (
                        trip_id, trip_day, category, amount_cny, title, note,
                        location_name, lat, lng, remaining_range_km
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        trip_id,
                        max(1, int(trip_day or 1)),
                        cat,
                        amt,
                        clean_title,
                        (note or "").strip(),
                        (location_name or "自驾沿线").strip(),
                        round(float(lat or 0.0), 6),
                        round(float(lng or 0.0), 6),
                        rem_val,
                    ),
                )
                eid = int(cur.lastrowid or 0)
                conn.commit()
                r = conn.execute("SELECT * FROM trip_expenses WHERE id = ?", (eid,)).fetchone()
                if r:
                    expense_row = self._enrich_row(dict(r))

        summary = self.get_ledger_and_range_summary(trip_id, current_driven_km=driven)
        return {
            "entry": expense_row,
            "total_cny": summary["total_cny"],
            "range_status": summary["range_status"],
        }

    def delete_entry(self, trip_id: str, expense_id: int) -> bool:
        with connect_memory_db(self.db_path) as conn:
            cur = conn.execute(
                "DELETE FROM trip_expenses WHERE id = ? AND trip_id = ?",
                (int(expense_id), trip_id),
            )
            conn.commit()
            return (cur.rowcount or 0) > 0

    def _enrich_row(self, d: dict[str, Any]) -> dict[str, Any]:
        cat = d.get("category") if d.get("category") in EXPENSE_CATEGORIES else "other"
        meta = EXPENSE_CATEGORIES[str(cat)]
        return {
            **d,
            "category": cat,
            "category_label": meta["label"],
            "category_badge": meta["badge"],
            "category_color": meta["color"],
        }

    def get_ledger_and_range_summary(
        self,
        trip_id: str,
        current_driven_km: float | None = None,
        next_supply_km: float | None = None,
        next_supply_name: str = "",
    ) -> dict[str, Any]:
        ensure_trip(self.db_path, trip_id)
        kin_km, kin_climb_m = self.compute_trip_kinematics(trip_id)
        driven = float(current_driven_km) if current_driven_km is not None else kin_km

        with connect_memory_db(self.db_path) as conn:
            meta_row = conn.execute(
                """
                SELECT current_day, estimated_range_km, range_anchor_driven_km,
                       range_anchor_elevation_gain_m, fuel_tank_full_range_km
                FROM trip_meta WHERE trip_id = ?
                """,
                (trip_id,),
            ).fetchone()
            rows = conn.execute(
                "SELECT * FROM trip_expenses WHERE trip_id = ? ORDER BY id DESC",
                (trip_id,),
            ).fetchall()

        est_range = float(meta_row["estimated_range_km"] or 0.0) if meta_row else 0.0
        anchor_km = float(meta_row["range_anchor_driven_km"] or 0.0) if meta_row else 0.0
        anchor_climb_m = float(meta_row["range_anchor_elevation_gain_m"] or 0.0) if meta_row else 0.0
        full_range = max(200.0, float(meta_row["fuel_tank_full_range_km"] or 600.0)) if meta_row else 600.0
        cur_day = max(1, int(meta_row["current_day"] or 1)) if meta_row else 1

        climb_since_anchor_m = max(0.0, round(kin_climb_m - anchor_climb_m, 1)) if est_range > 0 else 0.0
        # 山区/高原重力势能能耗修正：每净爬升 1000m 约折合多消耗 22km 平路表显续航（油电通用保守防抛锚折算）
        elevation_penalty_km = round((climb_since_anchor_m / 1000.0) * 22.0, 1) if est_range > 0 else 0.0
        flat_consumed = max(0.0, driven - anchor_km) if est_range > 0 else 0.0
        consumed = round(flat_consumed + elevation_penalty_km, 1) if est_range > 0 else 0.0
        live_rem = max(0.0, round(est_range - consumed, 1)) if est_range > 0 else 0.0
        range_pct = int(round(min(100.0, (live_rem / max(100.0, full_range)) * 100.0))) if est_range > 0 else 0

        is_alert = False
        warning_text = ""
        if est_range > 0:
            if next_supply_km is not None and next_supply_km > 0 and live_rem < (float(next_supply_km) / 0.78):
                is_alert = True
                sup_label = f"『{next_supply_name}』" if next_supply_name else "前方最近补给站"
                warning_text = (
                    f"续航预警：当前预计剩余续航 {live_rem:.0f}km，距{sup_label}约 {float(next_supply_km):.0f}km（高原爬坡能耗上浮），请务必及时补能！"
                )
            elif live_rem <= 90.0:
                is_alert = True
                sup_hint = f"（前方 {float(next_supply_km):.0f}km 有{next_supply_name or '补给站'}）" if next_supply_km else ""
                warning_text = f"低续航防抛锚预警：剩余续航仅约 {live_rem:.0f}km{sup_hint}，请尽快加油/充电！"

        cat_totals: dict[str, dict[str, Any]] = {
            k: {"category": k, "label": v["label"], "badge": v["badge"], "color": v["color"], "amount_cny": 0.0, "count": 0}
            for k, v in EXPENSE_CATEGORIES.items()
        }
        day_totals: dict[int, dict[str, Any]] = {}
        total_cny = 0.0
        expense_count = 0
        items_out: list[dict[str, Any]] = []

        for r in rows:
            d = self._enrich_row(dict(r))
            amt = float(d.get("amount_cny") or 0.0)
            if amt > 0:
                total_cny += amt
                expense_count += 1
                ck = str(d["category"])
                cat_totals[ck]["amount_cny"] = round(cat_totals[ck]["amount_cny"] + amt, 2)
                cat_totals[ck]["count"] += 1
                td = int(d.get("trip_day") or 1)
                if td not in day_totals:
                    day_totals[td] = {"trip_day": td, "amount_cny": 0.0, "count": 0}
                day_totals[td]["amount_cny"] = round(day_totals[td]["amount_cny"] + amt, 2)
                day_totals[td]["count"] += 1
            if len(items_out) < 80:
                items_out.append(d)

        total_cny = round(total_cny, 2)
        by_category = []
        for ck, info in sorted(cat_totals.items(), key=lambda kv: kv[1]["amount_cny"], reverse=True):
            pct = round((info["amount_cny"] / total_cny) * 100.0, 1) if total_cny > 0 and info["amount_cny"] > 0 else 0.0
            by_category.append({**info, "pct": pct})

        active_days_count = max(cur_day, len(day_totals), 1)
        return {
            "total_cny": total_cny,
            "expense_count": expense_count,
            "daily_avg_cny": round(total_cny / active_days_count, 1) if total_cny > 0 else 0.0,
            "categories_catalog": [
                {"id": k, "label": v["label"], "badge": v["badge"], "color": v["color"]}
                for k, v in EXPENSE_CATEGORIES.items()
            ],
            "by_category": by_category,
            "by_day": [day_totals[k] for k in sorted(day_totals.keys())],
            "items": items_out,
            "range_status": {
                "configured": est_range > 0,
                "configured_range_km": round(est_range, 1),
                "full_range_km": round(full_range, 1),
                "anchor_driven_km": round(anchor_km, 1),
                "consumed_since_anchor_km": round(consumed, 1),
                "climb_since_anchor_m": climb_since_anchor_m,
                "elevation_penalty_km": elevation_penalty_km,
                "live_remaining_range_km": live_rem,
                "range_pct": range_pct,
                "next_supply_km": round(float(next_supply_km), 1) if next_supply_km is not None else None,
                "next_supply_name": next_supply_name,
                "is_alert": is_alert,
                "low_range_warning": warning_text,
            },
        }


def _load_cjk_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\simsun.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    ]
    for fp in candidates:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _ratio_to_float(v: Any) -> float:
    if v is None:
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    if hasattr(v, "numerator") and hasattr(v, "denominator"):
        den = float(v.denominator)
        return float(v.numerator) / den if den != 0 else 0.0
    if isinstance(v, (tuple, list)) and len(v) == 2:
        den = float(v[1])
        return float(v[0]) / den if den != 0 else 0.0
    try:
        return float(v)
    except Exception:
        return 0.0


def _dms_to_deg(dms: Any, ref: Any) -> float:
    if not isinstance(dms, (tuple, list)) or len(dms) < 3:
        return 0.0
    deg = _ratio_to_float(dms[0]) + _ratio_to_float(dms[1]) / 60.0 + _ratio_to_float(dms[2]) / 3600.0
    ref_s = (ref.decode("ascii", errors="ignore") if isinstance(ref, bytes) else str(ref or "")).strip().upper()
    if ref_s in ("S", "W"):
        deg = -abs(deg)
    return round(deg, 6)


def parse_photo_exif(img: Image.Image) -> dict[str, Any]:
    """从上传照片中解析原始拍摄时间 (`DateTimeOriginal`) 与 EXIF GPS 经纬度海拔。"""
    captured_at = ""
    lat = 0.0
    lng = 0.0
    alt = 0.0
    has_gps = False

    try:
        exif = img.getexif()
        if exif:
            raw_dt = exif.get(36867) or exif.get(36868) or exif.get(306)
            if not raw_dt:
                try:
                    sub_exif = exif.get_ifd(0x8769)
                    if sub_exif:
                        raw_dt = sub_exif.get(36867) or sub_exif.get(36868)
                except Exception:
                    pass
            if raw_dt:
                s = (raw_dt.decode("utf-8", errors="ignore") if isinstance(raw_dt, bytes) else str(raw_dt)).strip("\x00 ")
                m = re.match(r"(\d{4})[:\-](\d{2})[:\-](\d{2})\s+(\d{2}:\d{2}:\d{2})", s)
                if m:
                    captured_at = f"{m.group(1)}-{m.group(2)}-{m.group(3)} {m.group(4)}"

            try:
                gps_ifd = exif.get_ifd(0x8825)
            except Exception:
                gps_ifd = {}
            if gps_ifd:
                lat_val = _dms_to_deg(gps_ifd.get(2), gps_ifd.get(1, "N"))
                lng_val = _dms_to_deg(gps_ifd.get(4), gps_ifd.get(3, "E"))
                if abs(lat_val) > 0.0001 and abs(lng_val) > 0.0001:
                    lat = lat_val
                    lng = lng_val
                    has_gps = True
                if 6 in gps_ifd:
                    alt_val = _ratio_to_float(gps_ifd.get(6))
                    alt_ref = gps_ifd.get(5, 0)
                    if alt_ref in (1, b"\x01"):
                        alt_val = -abs(alt_val)
                    alt = round(alt_val, 1)
    except Exception:
        pass

    return {
        "captured_at": captured_at,
        "lat": lat,
        "lng": lng,
        "altitude_m": alt,
        "has_gps": has_gps,
    }


class TimelapseReelAndImportService:
    """FFmpeg HUD 水印行车延时大片合成器 + 外部相机/手机照片批量导入自动时空对齐器。"""

    def __init__(self, db_path: Path, default_trips_dir: Path) -> None:
        self.db_path = db_path
        self.default_trips_dir = default_trips_dir
        self.default_trips_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_root(self, archive_dir_override: str = "") -> Path:
        raw = (archive_dir_override or "").strip()
        if raw:
            try:
                p = Path(raw)
                p.mkdir(parents=True, exist_ok=True)
                return p
            except Exception:
                pass
        self.default_trips_dir.mkdir(parents=True, exist_ok=True)
        return self.default_trips_dir

    def list_videos(self, trip_id: str) -> list[dict[str, Any]]:
        ensure_trip(self.db_path, trip_id)
        with connect_memory_db(self.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM timelapse_videos WHERE trip_id = ? ORDER BY id DESC LIMIT 20",
                (trip_id,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            fp = Path(str(d.get("file_path") or ""))
            if not fp.is_file():
                continue
            vid = int(d["id"])
            out.append(
                {
                    **d,
                    "play_url": f"/api/media/video/{vid}",
                    "download_url": f"/api/media/video/{vid}?download=1",
                }
            )
        return out

    def get_video_record(self, video_id: int) -> dict[str, Any] | None:
        with connect_memory_db(self.db_path) as conn:
            row = conn.execute("SELECT * FROM timelapse_videos WHERE id = ?", (int(video_id),)).fetchone()
        if not row:
            return None
        d = dict(row)
        fp = Path(str(d.get("file_path") or ""))
        if not fp.is_file():
            return None
        return d

    def delete_video(self, trip_id: str, video_id: int) -> bool:
        with connect_memory_db(self.db_path) as conn:
            row = conn.execute(
                "SELECT file_path FROM timelapse_videos WHERE id = ? AND trip_id = ?",
                (int(video_id), trip_id),
            ).fetchone()
            if not row:
                return False
            fp = Path(str(row["file_path"] or ""))
            conn.execute("DELETE FROM timelapse_videos WHERE id = ? AND trip_id = ?", (int(video_id), trip_id))
            conn.commit()
        try:
            if fp.is_file():
                fp.unlink()
        except Exception:
            pass
        return True

    def _collect_source_frames(self, trip_id: str, trip_day: int | None) -> list[dict[str, Any]]:
        frames: list[dict[str, Any]] = []
        seen_paths: set[str] = set()
        with connect_memory_db(self.db_path) as conn:
            if trip_day is not None and int(trip_day) > 0:
                tl_rows = conn.execute(
                    """
                    SELECT trip_day, captured_at, altitude_m, speed_kmh, nearest_place, file_path
                    FROM timelapse_frames
                    WHERE trip_id = ? AND trip_day = ?
                    ORDER BY captured_at ASC, id ASC
                    """,
                    (trip_id, int(trip_day)),
                ).fetchall()
            else:
                tl_rows = conn.execute(
                    """
                    SELECT trip_day, captured_at, altitude_m, speed_kmh, nearest_place, file_path
                    FROM timelapse_frames
                    WHERE trip_id = ?
                    ORDER BY trip_day ASC, captured_at ASC, id ASC
                    """,
                    (trip_id,),
                ).fetchall()

            for r in tl_rows:
                fp = str(r["file_path"] or "").strip()
                if fp and fp not in seen_paths and Path(fp).is_file():
                    seen_paths.add(fp)
                    frames.append(
                        {
                            "trip_day": int(r["trip_day"] or 1),
                            "captured_at": str(r["captured_at"] or ""),
                            "altitude_m": int(r["altitude_m"] or 0),
                            "speed_kmh": float(r["speed_kmh"] or 0.0),
                            "place": str(r["nearest_place"] or "自驾沿线"),
                            "file_path": fp,
                        }
                    )

            if len(frames) < 4:
                ev_sql = (
                    """
                    SELECT trip_day, event_time, altitude_m, speed_kmh, location_name, photo_path
                    FROM timeline_events
                    WHERE trip_id = ? AND trip_day = ? AND photo_path != ''
                    ORDER BY id ASC
                    """
                    if (trip_day is not None and int(trip_day) > 0)
                    else """
                    SELECT trip_day, event_time, altitude_m, speed_kmh, location_name, photo_path
                    FROM timeline_events
                    WHERE trip_id = ? AND photo_path != ''
                    ORDER BY trip_day ASC, id ASC
                    """
                )
                ev_args = (trip_id, int(trip_day)) if (trip_day is not None and int(trip_day) > 0) else (trip_id,)
                for er in conn.execute(ev_sql, ev_args).fetchall():
                    fp = str(er["photo_path"] or "").strip()
                    if fp and fp not in seen_paths and Path(fp).is_file():
                        seen_paths.add(fp)
                        frames.append(
                            {
                                "trip_day": int(er["trip_day"] or 1),
                                "captured_at": str(er["event_time"] or ""),
                                "altitude_m": int(er["altitude_m"] or 0),
                                "speed_kmh": float(er["speed_kmh"] or 0.0),
                                "place": str(er["location_name"] or "旅途打卡"),
                                "file_path": fp,
                            }
                        )
                frames.sort(key=lambda x: (x["trip_day"], x["captured_at"]))

        # 限制单次合成上限 360 帧以保证边缘主机数秒内极速出片
        if len(frames) > 360:
            stride = len(frames) / 360.0
            picked = [frames[min(len(frames) - 1, int(i * stride))] for i in range(359)]
            picked.append(frames[-1])
            return picked
        return frames

    @staticmethod
    def _render_hud_frame(
        src_img: Image.Image,
        trip_title: str,
        frame_meta: dict[str, Any],
        idx: int,
        total: int,
        font_title: Any,
        font_main: Any,
        font_sub: Any,
    ) -> Image.Image:
        target_w, target_h = 1280, 720
        canvas = ImageOps.fit(src_img.convert("RGB"), (target_w, target_h), method=Image.Resampling.BILINEAR).convert("RGBA")
        overlay = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        # 1. 左上角 REC 旅程胶囊
        day_num = int(frame_meta.get("trip_day") or 1)
        short_title = (trip_title or "自驾行车大片").strip()[:22]
        top_text = f"Day {day_num:02d}  |  {short_title}"
        draw.rounded_rectangle([(24, 20), (470, 62)], radius=12, fill=(9, 10, 15, 196), outline=(34, 211, 238, 120), width=1)
        draw.ellipse([(38, 35), (50, 47)], fill=(239, 68, 68, 245))
        draw.text((62, 28), top_text, font=font_sub, fill=(241, 245, 249, 255))

        # 2. 底部 OLED 防眩光遥测仪表带
        bar_top = target_h - 76
        draw.rectangle([(0, bar_top), (target_w, target_h)], fill=(9, 10, 15, 224))
        draw.line([(0, bar_top), (target_w, bar_top)], fill=(34, 211, 238, 150), width=2)

        place = str(frame_meta.get("place") or "自驾沿线").strip()[:24]
        cap_at = str(frame_meta.get("captured_at") or "")
        alt = int(frame_meta.get("altitude_m") or 0)
        spd = float(frame_meta.get("speed_kmh") or 0.0)

        draw.text((28, bar_top + 11), place, font=font_title, fill=(255, 255, 255, 255))
        draw.text((28, bar_top + 43), f"TrailMate Blackbox  ·  {cap_at}", font=font_sub, fill=(148, 163, 184, 240))

        alt_label = f"海拔 {alt} m"
        spd_label = f"车速 {spd:.0f} km/h"
        idx_label = f"#{idx + 1:03d}/{total:03d}"

        draw.text((760, bar_top + 20), alt_label, font=font_main, fill=(34, 211, 238, 255))
        draw.text((955, bar_top + 20), spd_label, font=font_main, fill=(52, 211, 153, 255))
        draw.text((1150, bar_top + 24), idx_label, font=font_sub, fill=(148, 163, 184, 230))

        # 底部青绿渐变进度条
        prog_w = max(8, int(round(((idx + 1) / max(1, total)) * target_w)))
        draw.rectangle([(0, target_h - 5), (prog_w, target_h)], fill=(34, 211, 238, 245))

        return Image.alpha_composite(canvas, overlay).convert("RGB")

    def _encode_reel_sync(
        self,
        source_frames: list[dict[str, Any]],
        trip_title: str,
        fps: int,
        out_path: Path,
    ) -> tuple[str, int, float]:
        eff_fps = max(4, min(30, int(fps or 10)))
        font_title = _load_cjk_font(23, bold=True)
        font_main = _load_cjk_font(21, bold=True)
        font_sub = _load_cjk_font(15, bold=False)

        total_src = len(source_frames)
        # 若源照片较少（例如刚发车仅 1~8 张），自动为每张照片驻留多帧，保证合成视频至少 ~3 秒丝滑可播
        min_video_frames = max(eff_fps * 3, total_src)
        hold_repeat = max(1, (min_video_frames + total_src - 1) // total_src)

        rendered_jpegs: list[bytes] = []
        rendered_rgbs: list[Image.Image] = []
        ffmpeg_bin = shutil.which("ffmpeg")

        for idx, meta in enumerate(source_frames):
            try:
                with Image.open(meta["file_path"]) as raw_im:
                    hud_rgb = self._render_hud_frame(
                        raw_im,
                        trip_title=trip_title,
                        frame_meta=meta,
                        idx=idx,
                        total=total_src,
                        font_title=font_title,
                        font_main=font_main,
                        font_sub=font_sub,
                    )
            except Exception:
                continue

            if ffmpeg_bin:
                buf = io.BytesIO()
                hud_rgb.save(buf, format="JPEG", quality=90)
                jpg_bytes = buf.getvalue()
                for _ in range(hold_repeat):
                    rendered_jpegs.append(jpg_bytes)
            else:
                for _ in range(hold_repeat):
                    rendered_rgbs.append(hud_rgb)

        encoded_frames = len(rendered_jpegs) or len(rendered_rgbs)
        if encoded_frames == 0:
            raise RuntimeError("no_valid_frames_to_encode")

        encoder_used = "ffmpeg_h264"
        if ffmpeg_bin and rendered_jpegs:
            cmd = [
                ffmpeg_bin,
                "-y",
                "-f",
                "image2pipe",
                "-vcodec",
                "mjpeg",
                "-framerate",
                str(eff_fps),
                "-i",
                "-",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-preset",
                "ultrafast",
                "-crf",
                "23",
                "-movflags",
                "+faststart",
                str(out_path),
            ]
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=creationflags,
            )
            _, err_bytes = proc.communicate(input=b"".join(rendered_jpegs), timeout=90)
            if proc.returncode != 0 or not out_path.is_file() or out_path.stat().st_size < 256:
                raise RuntimeError(f"ffmpeg_failed:{err_bytes.decode('utf-8', errors='ignore')[:200]}")
        else:
            import cv2
            import numpy as np

            encoder_used = "opencv_mp4"
            fourcc = cv2.VideoWriter_fourcc(*"mp4v")
            writer = cv2.VideoWriter(str(out_path), fourcc, float(eff_fps), (1280, 720))
            for im in rendered_rgbs:
                bgr = cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)
                writer.write(bgr)
            writer.release()

        duration_sec = round(encoded_frames / float(eff_fps), 1)
        return (encoder_used, total_src, duration_sec)

    async def synthesize_timelapse_mp4(
        self,
        trip_id: str,
        trip_title: str,
        trip_day: int | None = None,
        fps: int = 10,
        archive_dir_override: str = "",
        archiver: Any | None = None,
        camera_rig: Any | None = None,
        fallback_telemetry: dict[str, Any] | None = None,
        fallback_place: str = "自驾沿线",
    ) -> dict[str, Any]:
        """合成带 HUD 遥测水印的 H.264 MP4 行车延时视频并写入 `timelapse_videos`。"""
        ensure_trip(self.db_path, trip_id)
        source_frames = self._collect_source_frames(trip_id, trip_day)

        # 若刚发车或刚重置尚无底片，自动用当前相机组连抓 3 帧生成首支延时短片，确保零阻塞即点即出片
        if not source_frames and archiver is not None and camera_rig is not None:
            tel = fallback_telemetry or {"lat": 30.05, "lng": 101.96, "altitude_m": 3200, "speed_kmh": 58.0, "heading_deg": 265.0}
            eff_day = int(trip_day) if (trip_day and int(trip_day) > 0) else 1
            for i in range(3):
                await archiver.maybe_capture_timelapse(
                    trip_id=trip_id,
                    trip_day=eff_day,
                    camera_rig=camera_rig,
                    telemetry=tel,
                    nearest_place=fallback_place,
                    archive_dir_override=archive_dir_override,
                    interval_sec=1,
                    now_mono=time.monotonic() + i * 10.0 + 100.0,
                )
            source_frames = self._collect_source_frames(trip_id, trip_day)

        if not source_frames:
            return {"ok": False, "error": "当前旅程暂无可合成的延时底片或打卡照片，请先拍摄或开启延时记录。"}

        root = self._resolve_root(archive_dir_override)
        vid_dir = root / trip_id / "videos"
        vid_dir.mkdir(parents=True, exist_ok=True)
        day_tag = f"Day{int(trip_day):02d}" if (trip_day is not None and int(trip_day) > 0) else "AllDays"
        ts_str = time.strftime("%Y%m%d_%H%M%S")
        out_path = vid_dir / f"Timelapse_{trip_id}_{day_tag}_{ts_str}.mp4"

        encoder_used, src_cnt, duration_sec = await asyncio.to_thread(
            self._encode_reel_sync,
            source_frames,
            trip_title,
            fps,
            out_path,
        )
        size_mb = round(out_path.stat().st_size / (1024.0 * 1024.0), 2) if out_path.is_file() else 0.0
        eff_day_col = int(trip_day) if (trip_day is not None and int(trip_day) > 0) else 0
        title_str = (
            f"Day {eff_day_col} 行车延时大片（{src_cnt} 帧）"
            if eff_day_col > 0
            else f"全程行车延时大片（{src_cnt} 帧）"
        )

        with connect_memory_db(self.db_path) as conn:
            cur = conn.execute(
                """
                INSERT INTO timelapse_videos (
                    trip_id, trip_day, title, frame_count, fps, duration_sec, file_path, file_size_mb, encoder
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trip_id,
                    eff_day_col,
                    title_str,
                    int(src_cnt),
                    max(4, min(30, int(fps or 10))),
                    duration_sec,
                    str(out_path),
                    size_mb,
                    encoder_used,
                ),
            )
            vid_id = int(cur.lastrowid or 0)
            conn.commit()
            row = conn.execute("SELECT * FROM timelapse_videos WHERE id = ?", (vid_id,)).fetchone()

        rec = dict(row) if row else {"id": vid_id, "title": title_str}
        return {
            "ok": True,
            "video": {
                **rec,
                "play_url": f"/api/media/video/{vid_id}",
                "download_url": f"/api/media/video/{vid_id}?download=1",
            },
        }

    def _match_blackbox_gps_by_time(self, trip_id: str, captured_at: str) -> dict[str, Any] | None:
        if not captured_at:
            return None
        with connect_memory_db(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT recorded_at, lat, lng, altitude_m, speed_kmh,
                       ABS(strftime('%s', recorded_at) - strftime('%s', ?)) AS diff_sec
                FROM telemetry_logs
                WHERE trip_id = ?
                ORDER BY diff_sec ASC, id DESC
                LIMIT 1
                """,
                (captured_at, trip_id),
            ).fetchone()
        if not row:
            return None
        return dict(row)

    async def import_external_photos(
        self,
        trip_id: str,
        default_day: int,
        started_date: str,
        uploads: list[dict[str, Any]],
        capsule_service: Any,
        timeline_service: Any,
        roadbook: Any,
        fallback_pos: dict[str, Any],
        caption: str = "",
        archive_dir_override: str = "",
    ) -> dict[str, Any]:
        """
        批量导入手机/运动相机/无人机外部照片：
        - 自动读取 EXIF 拍摄时间与 GPS；
        - 若无 EXIF GPS（如微单 / 大疆 Action 未连手机），自动按拍摄时刻检索黑匣子 `telemetry_logs` 最近轨迹点反填经纬度与海拔！
        - 自动归档至本地目录、写入带 GPS EXIF 的标准图、生成手账胶囊并按真实拍摄时刻插入 `timeline_events`。
        """
        ensure_trip(self.db_path, trip_id)
        root = self._resolve_root(archive_dir_override)
        imported_items: list[dict[str, Any]] = []

        for idx, item in enumerate(uploads):
            raw_bytes: bytes = item.get("content") or b""
            orig_name = str(item.get("filename") or f"photo_{idx + 1}.jpg")
            mtime_ms = item.get("client_mtime_ms")
            if not raw_bytes:
                continue

            try:
                im = Image.open(io.BytesIO(raw_bytes))
                exif_info = parse_photo_exif(im)
                rgb = ImageOps.exif_transpose(im).convert("RGB")
            except Exception:
                continue

            captured_at = exif_info["captured_at"]
            if not captured_at and mtime_ms:
                try:
                    ts_sec = float(mtime_ms) / 1000.0
                    if ts_sec > 946684800:
                        captured_at = dt.datetime.fromtimestamp(ts_sec).strftime("%Y-%m-%d %H:%M:%S")
                except Exception:
                    pass
            if not captured_at:
                captured_at = time.strftime("%Y-%m-%d %H:%M:%S")

            # 根据拍摄日期与旅程出发日期自动推算所属 Day N
            inferred_day = max(1, int(default_day or 1))
            try:
                cap_date = dt.date.fromisoformat(captured_at[:10])
                start_d = dt.date.fromisoformat(started_date[:10])
                delta_d = (cap_date - start_d).days + 1
                if 1 <= delta_d <= 60:
                    inferred_day = delta_d
            except Exception:
                pass

            lat = float(exif_info["lat"])
            lng = float(exif_info["lng"])
            alt = float(exif_info["altitude_m"])
            spd = 0.0
            geo_source = "exif_gps"

            matched_track = self._match_blackbox_gps_by_time(trip_id, captured_at)
            if not exif_info["has_gps"]:
                if matched_track is not None:
                    lat = float(matched_track.get("lat") or 0.0)
                    lng = float(matched_track.get("lng") or 0.0)
                    alt = float(matched_track.get("altitude_m") or 0.0)
                    spd = float(matched_track.get("speed_kmh") or 0.0)
                    geo_source = "blackbox_track_match"
                else:
                    lat = float(fallback_pos.get("lat") or 0.0)
                    lng = float(fallback_pos.get("lng") or 0.0)
                    alt = float(fallback_pos.get("altitude_m") or 0.0)
                    spd = float(fallback_pos.get("speed_kmh") or 0.0)
                    geo_source = "cockpit_fallback"
            elif abs(alt) < 1.0 and matched_track is not None:
                alt = float(matched_track.get("altitude_m") or 0.0)

            route_ctx = roadbook.get_route_context(lat, lng, alt)
            nearest_ms = route_ctx.get("nearest_milestone")
            place_name = (
                str(nearest_ms["name"])
                if nearest_ms and nearest_ms.get("name")
                else str(route_ctx.get("current_section") or "自驾沿线")
            )
            section_name = str(route_ctx.get("current_section") or place_name)
            if abs(alt) < 1.0 and nearest_ms and nearest_ms.get("altitude_m"):
                alt = float(nearest_ms["altitude_m"])

            if max(rgb.size) > 1920:
                rgb.thumbnail((1920, 1920), Image.Resampling.LANCZOS)

            imp_dir = root / trip_id / f"Day{inferred_day:02d}" / "external_imports"
            imp_dir.mkdir(parents=True, exist_ok=True)
            safe_stem = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", Path(orig_name).stem).strip("_")[:24] or "cam"
            out_path = imp_dir / f"EXT_{int(time.time() * 1000)}_{idx:02d}_{safe_stem}.jpg"
            exif_bytes = build_gps_exif_bytes(lat, lng, alt)
            await asyncio.to_thread(rgb.save, out_path, "JPEG", quality=88, exif=exif_bytes)

            thumb_url = _make_thumb_data_url(str(out_path), max_size=(960, 540), quality=78)
            geo_badge = "EXIF原生坐标" if geo_source == "exif_gps" else ("黑匣子轨迹自动对齐坐标" if geo_source == "blackbox_track_match" else "当前座舱位置对齐")
            note_txt = (caption or "").strip() or f"导入外部大片《{Path(orig_name).name}》（{geo_badge} · 拍摄于 {captured_at}）"

            cap = capsule_service.create_capsule(
                trip_day=inferred_day,
                source_mode="explicit_journal",
                section_name=section_name,
                nearest_milestone=place_name,
                lat=lat,
                lng=lng,
                altitude_m=alt,
                speed_kmh=spd,
                user_raw_text=note_txt,
                media_items=[
                    {
                        "camera_slot": "external",
                        "captured_at": captured_at,
                        "saved_path": str(out_path),
                        "data_url": thumb_url,
                    }
                ],
                custom_tags=["外部大片", "轨迹对齐" if geo_source == "blackbox_track_match" else "相机导入"],
                importance=4,
            )
            ev = timeline_service.record_event(
                trip_day=inferred_day,
                event_type="journal_snap",
                title=f"📷 外部大片：{place_name}",
                summary=note_txt,
                location_name=place_name,
                lat=lat,
                lng=lng,
                altitude_m=alt,
                speed_kmh=spd,
                capsule_id=int(cap["id"]),
                photo_path=str(out_path),
                thumb_data_url=_make_thumb_data_url(str(out_path)),
                starred=True,
                event_time_override=captured_at,
            )
            imported_items.append(
                {
                    "filename": orig_name,
                    "captured_at": captured_at,
                    "trip_day": inferred_day,
                    "place_name": place_name,
                    "lat": round(lat, 6),
                    "lng": round(lng, 6),
                    "altitude_m": int(round(alt)),
                    "geo_source": geo_source,
                    "geo_badge": geo_badge,
                    "capsule_id": int(cap["id"]),
                    "timeline_event_id": int(ev["id"]),
                    "photo_url": f"/api/media/timeline/{ev['id']}",
                }
            )

        return {
            "ok": True,
            "imported_count": len(imported_items),
            "items": imported_items,
        }
