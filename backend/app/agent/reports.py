"""Host-verified trip statistics and immutable, trip-scoped downloads."""

import asyncio
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from PIL import Image, ImageOps

from . import sandbox
from .ledger import Missing, encode, uid
from .planning import confirmed_days, itinerary

REPORTS = {"daily_review", "artifact_job"}
METHOD = (
    "里程为同一旅程相邻 GPS 点之间的球面距离之和，按后一个点的记录日期归属。"
    "超过 5 分钟的断点、异常跳点和非递增时间不计入里程。"
    "爬升累计连续点间的正海拔差，未校准海拔漂移。真实轨迹优先，仿真单独标注。"
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Reports:
    def __init__(self, service):
        self.service = service
        self.store = service.store
        self.root = service.directory / "reports"

    async def tracks(self, job, export):
        options = {}
        if os.name == "nt":
            options["creationflags"] = (
                subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW
            )
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-X",
            "utf8",
            str(Path(__file__).with_name("track_reader.py")),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            **options,
        )
        request = {
            "uri": Path(self.store.path).resolve().as_uri() + "?mode=ro",
            "trip": job["trip_id"],
            "export": export,
        }
        try:
            raw, _ = await asyncio.wait_for(
                proc.communicate(encode(request).encode()), 60
            )
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        if proc.returncode:
            raise OSError("TRACK_READ_FAILED")
        head, _, gpx = raw.partition(b"\n")
        return json.loads(head), gpx

    def read(self, job, snapshot):
        trip = job["trip_id"]
        data = json.loads(job["input"])
        with self.store.db(False) as db:
            meta = db.execute(
                "SELECT * FROM trip_meta WHERE trip_id=?", (trip,)
            ).fetchone()
            if not meta:
                raise Missing()
            day = data.get("constraints", {}).get("day") or meta["current_day"]
            if type(day) != int or not 1 <= day <= 366:
                raise ValueError("day")
            daily = job["kind"] == "daily_review"
            selected = day if daily else None
            simulated, stats = snapshot["simulated"], snapshot["stats"]
            if daily:
                date = db.execute(
                    "SELECT date(?,?)", (meta["started_date"], f"+{day - 1} days")
                ).fetchone()[0]
                stats["days"] = {k: v for k, v in stats["days"].items() if k == date}
            _, stops = itinerary(db, trip)
            progress = {
                "total": len(stops),
                "visited": sum(bool(n["visited_at"]) for n in stops.values()),
                "next_stop": next(
                    (n["name"] for n in stops.values() if not n["visited_at"]), None
                ),
            }
            facts = {
                "confirmed_days": [
                    d
                    for d in confirmed_days(db, trip)
                    if selected is None or d["day"] == selected
                ],
                "progress": progress,
                "title": meta["trip_title"],
                "day": selected,
                "stats": stats,
                "method": METHOD,
                "simulated": simulated,
                "origin": meta["origin_name"],
                "destination": meta["destination_name"],
            }
            for name, table, fields in [
                ("events", "timeline_events", "id,trip_day,event_time,title,summary"),
                (
                    "journal",
                    "memory_capsules",
                    "id,trip_day,user_raw_text,nearest_milestone",
                ),
                (
                    "conversation",
                    "dialogue_turns",
                    "turn_uid,trip_day,role,spoken_text",
                ),
            ]:
                if name == "conversation" and "conversation" not in data.get(
                    "source_refs", []
                ):
                    continue
                condition = ""
                if name == "conversation":
                    condition = """ AND id>(SELECT review_floor FROM agent_trip_state WHERE trip_id=dialogue_turns.trip_id)
                        AND NOT EXISTS (SELECT 1 FROM agent_evidence e WHERE e.trip_id=dialogue_turns.trip_id
                        AND e.source_id=turn_uid AND e.source_type='dialogue' AND e.revoked_at IS NOT NULL)"""
                facts[name] = [
                    dict(x)
                    for x in db.execute(
                        f"SELECT {fields} FROM {table} WHERE trip_id=? AND (? IS NULL OR trip_day=?) {condition} ORDER BY id DESC LIMIT 80",
                        (trip, selected, selected),
                    )
                ]
            facts["commitments"] = [
                dict(x)
                for x in db.execute(
                    """SELECT origin_id,kind,state,condition FROM agent_commitments
                WHERE trip_id=? AND epoch=? AND state NOT IN ('muted','completed','cancelled') LIMIT 30""",
                    (trip, job["epoch"]),
                )
            ]
            facts["descriptions"] = [
                dict(x)
                for x in db.execute(
                    """SELECT m.id,c.trip_day,m.vlm_summary
                FROM capsule_media m JOIN memory_capsules c ON c.id=m.capsule_id WHERE c.trip_id=?
                AND (? IS NULL OR c.trip_day=?) AND m.vlm_summary<>'' LIMIT 30""",
                    (trip, selected, selected),
                )
            ]
            photos = []
            if "photos" in data.get("source_refs", []):
                photos = [
                    dict(x)
                    for x in db.execute(
                        """SELECT id,trip_day,nearest_place,file_path,captured_at
                    FROM (SELECT *,row_number() OVER(PARTITION BY trip_day,segment ORDER BY captured_at DESC,id DESC) AS rn
                    FROM (SELECT *,ntile(3) OVER(PARTITION BY trip_day ORDER BY captured_at,id) AS segment
                    FROM timelapse_frames WHERE trip_id=? AND (? IS NULL OR trip_day=?)))
                    WHERE rn<=2 ORDER BY rn,trip_day,captured_at LIMIT 120""",
                        (trip, selected, selected),
                    )
                ]
            root = Path(meta["archive_dir"] or self.service.host.trip_manager.trips_dir)
        return facts, photos, root

    def publish(self, job, facts, photos, root, extra, issues):
        trip = job["trip_id"]
        if not re.fullmatch(r"[\w-]+", trip):
            raise ValueError("trip")
        self.root.mkdir(parents=True, exist_ok=True)
        lines = [
            facts["title"],
            "仿真轨迹" if facts["simulated"] else "实测轨迹",
            METHOD,
        ]
        if not facts["stats"]["days"]:
            lines.append("没有对应日期的 GPS 数据。")
            issues.append("未找到对应轨迹")
        for date, s in facts["stats"]["days"].items():
            lines.append(
                f"{date} · {s['km']} 公里 · 累计爬升 {s['gain_m']} 米 · 数据缺口 {s['gaps']} 处"
            )
        progress = facts["progress"]
        if progress["total"]:
            lines.append(
                f"截至整理时已打卡 {progress['visited']} / {progress['total']} 个路线节点。"
            )
            if progress["next_stop"]:
                lines.append("下一处未打卡地点 · " + progress["next_stop"])
        else:
            lines.append("没有固定节点，无法计算路线完成度。")
        if facts["confirmed_days"]:
            lines.append("已确认的分日安排（车程为确认时估计）")
            for entry in facts["confirmed_days"]:
                lines.append(
                    f"第 {entry['day']} 天 · {' → '.join(entry['names'])} · "
                    f"预计驾驶 {entry['drive']} 分钟 · 已打卡 {entry['visited']}/{len(entry['names']) - 1} 个到达点"
                )
        lines.append("时间轴")
        lines.extend(
            f"{e['event_time']} {e['title']} {e['summary']}"
            for e in reversed(facts["events"])
        )
        lines.append("手账原话")
        lines.extend(str(x["user_raw_text"] or "") for x in reversed(facts["journal"]))
        if facts["descriptions"]:
            lines.append("手账已有图片描述（未经本次复核）")
            lines.extend(
                f"第 {item['trip_day']} 天 · {item['vlm_summary']}"
                for item in facts["descriptions"]
            )
        if facts.get("conversation"):
            lines.append("对话摘录")
            lines.extend(
                f"{'用户' if item['role'] == 'user' else '旅伴'} · {item['spoken_text']}"
                for item in reversed(facts["conversation"])
            )
        lines.append("未完成事项")
        lines.extend(x["condition"] for x in facts["commitments"])
        if extra:
            lines.extend(["旅伴建议（待核对）", extra])
        content = io.BytesIO()
        manifest = []
        seen = set()
        with zipfile.ZipFile(content, "w", zipfile.ZIP_DEFLATED) as archive:

            def add(name, raw, source):
                if content.tell() + len(raw) > 64 * 1024 * 1024:
                    raise ValueError("OUTPUT_LIMIT")
                manifest.append(
                    {
                        "name": name,
                        "format": Path(name).suffix[1:],
                        "bytes": len(raw),
                        "sha256": sha(raw),
                        "source": source,
                    }
                )
                archive.writestr(name, raw)

            counts = {}
            facts["selected_photos"] = []
            for photo in photos:
                day = photo["trip_day"]
                if len(seen) >= 60 or counts.get(day, 0) >= 3:
                    continue
                file = Path(photo["file_path"])
                try:
                    folder = root / trip / f"Day{photo['trip_day']:02d}" / "timelapse"
                    if (
                        file.is_symlink()
                        or not file.is_file()
                        or file.suffix.lower() != ".jpg"
                        or file.resolve().parent != folder.resolve()
                        or file.stat().st_size > 16 * 1024 * 1024
                        or not folder.resolve().is_relative_to(root.resolve() / trip)
                    ):
                        raise ValueError("photo")
                    with Image.open(file, formats=["JPEG"]) as im:
                        if im.width * im.height > 24000000:
                            raise ValueError("size")
                        copy = ImageOps.exif_transpose(im).convert("RGB")
                        copy.thumbnail((1440, 1080))
                        out = io.BytesIO()
                        copy.save(out, "JPEG", quality=85)
                    raw = out.getvalue()
                    if sha(raw) not in seen:
                        if content.tell() + len(raw) > 60 * 1024 * 1024:
                            issues.append("已达照片容量限制，后续底片未收录")
                            break
                        counts[day] = counts.get(day, 0) + 1
                        facts["selected_photos"].append(
                            {k: v for k, v in photo.items() if k != "file_path"}
                        )
                        seen.add(sha(raw))
                        add(
                            f"photos/{photo['id']}.jpg", raw, f"timelapse:{photo['id']}"
                        )
                except (OSError, ValueError, Image.DecompressionBombError):
                    issues.append(f"照片 {photo['id']} 不可用")
            if not seen and "photos" in json.loads(job["input"]).get("source_refs", []):
                issues.append("没有可用的授权照片，选片尚未完成")
            if issues:
                lines.extend(["数据缺口", *issues])
            add("report.txt", "\n\n".join(lines).encode(), "trip")
            add("facts.json", encode(facts).encode(), "local")
            archive.writestr("manifest.json", encode({"version": 1, "files": manifest}))
        blob = content.getvalue()
        ident = uid()
        key = ident + ".zip"
        temp = self.root / (ident + ".partial")
        with temp.open("xb") as stream:
            stream.write(blob)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(self.root / key)
        info = {
            "id": ident,
            "bytes": len(blob),
            "digest": sha(blob),
            "photos": len(seen),
        }

        def register(db, row, payload, result):
            # Link every included conversation and commitment to its source.
            # A withdrawal racing report creation must abort the whole publication.
            sources = {x["origin_id"] for x in facts["commitments"]}
            for turn in facts.get("conversation", []):
                turn_id = turn["turn_uid"]
                db.execute(
                    """INSERT OR IGNORE INTO agent_evidence
                    (evidence_id,trip_id,epoch,source_type,source_id,version,observed_at)
                    SELECT ?,trip_id,?,'dialogue',turn_uid,1,CAST(strftime('%s',created_at,'utc') AS INTEGER)*1000
                    FROM dialogue_turns WHERE trip_id=? AND turn_uid=? AND spoken_text=?""",
                    (uid(), row["epoch"], trip, turn_id, turn["spoken_text"]),
                )
                evidence = db.execute(
                    """SELECT evidence_id FROM agent_evidence WHERE trip_id=? AND epoch=?
                    AND source_type='dialogue' AND source_id=? AND revoked_at IS NULL""",
                    (trip, row["epoch"], turn_id),
                ).fetchone()
                if not evidence:
                    raise ValueError("SOURCE_WITHDRAWN")
                sources.add(evidence[0])
            for source in sources:
                linked = db.execute(
                    """INSERT OR IGNORE INTO agent_sources(task_id,evidence_id)
                    SELECT ?,evidence_id FROM agent_evidence WHERE trip_id=? AND epoch=? AND
                    evidence_id=? AND revoked_at IS NULL""",
                    (row["task_id"], trip, row["epoch"], source),
                )
                if (
                    not linked.rowcount
                    and not db.execute(
                        "SELECT 1 FROM agent_sources WHERE task_id=? AND evidence_id=?",
                        (row["task_id"], source),
                    ).fetchone()
                ):
                    raise ValueError("SOURCE_WITHDRAWN")
            db.execute(
                "INSERT INTO agent_artifacts VALUES(?,?,?,?,?,?,'ready',?)",
                (
                    ident,
                    result,
                    key,
                    "application/zip",
                    info["bytes"],
                    info["digest"],
                    self.store.now()
                    + 86400000
                    * max(1, self.service.settings.slow_agent_retention_days),
                ),
            )
            self.store.event(db, row["task_id"], row["revision"], "artifact_ready")
            if (
                info["photos"]
                and db.execute(
                    "SELECT 1 FROM agent_schedule WHERE task_id=?", (row["task_id"],)
                ).fetchone()
            ):
                db.execute(
                    "UPDATE agent_schedule SET completed_by=? WHERE task_id=?",
                    (ident, row["task_id"]),
                )
                db.execute(
                    """UPDATE agent_commitments SET state='completed',completed_by=?
                           WHERE task_id=? AND kind='promise' AND state='watching'""",
                    ("artifact:" + ident, row["task_id"]),
                )

        days = list(facts["stats"]["days"].values())
        summary = f"{lines[0]} · {lines[1]}。"
        if days:
            summary += (
                f"共 {len(days)} 天，记录里程 {sum(d['km'] for d in days):.2f} 公里，"
                f"累计爬升 {sum(d['gain_m'] for d in days):.0f} 米，"
                f"数据缺口 {sum(d['gaps'] for d in days)} 处。"
            )
        else:
            summary += "没有对应日期的 GPS 数据。"
        if "photos" in json.loads(job["input"]).get("source_refs", []):
            summary += f"已收录 {len(seen)} 张照片。"
        return {
            "summary": summary,
            "missing": issues,
            "artifact": info,
            "notes": [extra] if extra else [],
        }, register

    def download(self, trip, ident):
        with self.store.db(False) as db:
            item = db.execute(
                """SELECT f.* FROM agent_artifacts f JOIN agent_results a USING(result_id)
                JOIN agent_tasks t USING(task_id) JOIN agent_trip_state s USING(trip_id,epoch)
                WHERE f.artifact_id=? AND t.trip_id=? AND f.status='ready' AND f.expires_at>?
                AND t.current_revision=a.revision""",
                (ident, trip, self.store.now()),
            ).fetchone()
        if not item or not re.fullmatch("[0-9a-f]{32}\\.zip", item["object_key"]):
            raise Missing()
        path = self.root / item["object_key"]
        if (
            path.is_symlink()
            or not path.is_file()
            or path.stat().st_size != item["bytes"]
        ):
            raise Missing()
        raw = path.read_bytes()
        if sha(raw) != item["digest"]:
            raise Missing()
        return raw

    async def run(self, job):
        started = time.monotonic()
        service = self.service
        export = (
            service.settings.slow_agent_allow_exec and job["kind"] == "artifact_job"
        )
        snapshot, gpx = await self.tracks(job, export)
        facts, photos, root = await asyncio.to_thread(self.read, job, snapshot)
        issues, metrics, extra = (
            [],
            {"slot": "local", "model_calls": 0, "tools": 0, "tokens": 0},
            "",
        )
        if export:
            try:
                if not gpx:
                    raise ValueError("GPX_UNAVAILABLE")
                checked = await sandbox.analyze(gpx)
                if checked != facts["stats"]:
                    raise ValueError("INPUT_CHANGED")
                metrics["tools"] = 1
                facts["gpx_stats"] = checked
            except (OSError, ValueError, TimeoutError):
                issues.append("隔离环境未完成 GPX 复核，保留本地统计")
        data = json.loads(job["input"])
        if data.get("allow_cloud") or data.get("constraints", {}).get("enrich"):
            extra, usage = await service.enrich(job, facts)
            usage["tools"] = metrics["tools"] + usage.get("tools", 0)
            metrics.update(usage)
            if not extra:
                issues.append("未能生成模型建议，已保留事实报告")
        await asyncio.to_thread(self.store.heartbeat, job)
        payload, register = await asyncio.to_thread(
            self.publish, job, facts, photos, root, extra, issues
        )
        metrics["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        try:
            await asyncio.to_thread(
                self.store.finish,
                job,
                "partial" if issues else "succeeded",
                payload=payload,
                refs=["local"],
                metrics=metrics,
                project=register,
            )
        except Exception:
            (self.root / (payload["artifact"]["id"] + ".zip")).unlink(missing_ok=True)
            raise
