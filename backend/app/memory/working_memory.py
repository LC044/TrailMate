"""
L0 瞬时工作记忆与「已播报进度对齐」(WorkingMemory & Spoken-Progress Alignment)：
- 维护最近 N 轮原汁原味对话以支撑接梗连贯性；
- 配合副驾平板 WebAudio 的 `sentence_ack` 回执，一旦主驾中途开口打断 (`interrupt`)，
  精确截断未实际播出的后半段句子并标注打断态，彻底消除“误以为自己把整段话都讲完了”的交互割裂！
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .trip_state import connect_memory_db


@dataclass
class ActiveAssistantTurn:
    turn_uid: str
    trip_day: int
    planned_sentences: list[str] = field(default_factory=list)
    acked_indices: set[int] = field(default_factory=set)
    acked_texts: dict[int, str] = field(default_factory=dict)
    was_interrupted: bool = False
    finalized: bool = False
    require_ack: bool = False
    generated: bool = False

    def planned_full_text(self) -> str:
        return "".join(self.planned_sentences).strip()

    def effective_spoken_text(self) -> str:
        if self.require_ack:
            return "".join(self.planned_sentences[i] for i in sorted(self.acked_indices)
                           if 0 <= i < len(self.planned_sentences)).strip()
        if not self.was_interrupted:
            return self.planned_full_text()

        if self.acked_indices:
            max_idx = max(self.acked_indices)
            spoken_parts = [
                self.acked_texts.get(i) or (self.planned_sentences[i] if i < len(self.planned_sentences) else "")
                for i in range(max_idx + 1)
            ]
            spoken = "".join(spoken_parts).strip()
            if max_idx + 1 < len(self.planned_sentences):
                return f"{spoken} [后半句未播完，主驾开口插话打断]"
            return spoken

        # 第一句尚未播完就被打断
        if self.planned_sentences:
            head = self.planned_sentences[0][:14].strip()
            return f"{head}… [刚开口即被主驾插话打断]"
        return "[刚准备开口即被主驾打断]"


class WorkingMemory:
    def __init__(self, db_path: Path, trip_id: str, max_turns: int = 32) -> None:
        self.db_path = db_path
        self.trip_id = trip_id
        self.max_turns = max_turns
        self._turns: list[dict[str, str]] = []
        self._active_turn: ActiveAssistantTurn | None = None
        self.restore_recent_from_db()

    def restore_recent_from_db(self) -> None:
        """启动时从 SQLite 恢复最近几轮对话，车载熄火短时重启亦不断片。"""
        try:
            with connect_memory_db(self.db_path) as conn:
                rows = conn.execute(
                    """
                    SELECT role, spoken_text
                    FROM dialogue_turns
                    WHERE trip_id = ? AND role IN ('user', 'assistant')
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (self.trip_id, self.max_turns),
                ).fetchall()
            restored = [
                {"role": r["role"], "content": r["spoken_text"]}
                for r in reversed(rows)
                if r["spoken_text"]
            ]
            self._turns = restored[-self.max_turns :]
        except Exception:
            self._turns = []

    def append_user_turn(self, text: str, trip_day: int) -> str:
        # 若上一轮助手回复尚未完结，先正常落库
        self.finalize_active_turn()
        uid = f"u_{uuid.uuid4().hex[:10]}"
        clean = text.strip()
        if not clean:
            return uid
        self._turns.append({"role": "user", "content": clean})
        if len(self._turns) > self.max_turns * 2:
            self._turns = self._turns[-(self.max_turns * 2) :]

        with connect_memory_db(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO dialogue_turns (turn_uid, trip_id, trip_day, role, planned_text, spoken_text, was_interrupted, consolidated)
                VALUES (?, ?, ?, 'user', ?, ?, 0, 0)
                """,
                (uid, self.trip_id, trip_day, clean, clean),
            )
            conn.commit()
        return uid

    def begin_assistant_turn(self, trip_day: int, *, require_ack: bool = False) -> str:
        self.finalize_active_turn()
        uid = f"a_{uuid.uuid4().hex[:10]}"
        self._active_turn = ActiveAssistantTurn(turn_uid=uid, trip_day=trip_day, require_ack=require_ack)
        return uid

    def add_planned_sentence(self, turn_uid: str, sentence: str) -> int:
        if self._active_turn and self._active_turn.turn_uid == turn_uid:
            idx = len(self._active_turn.planned_sentences)
            self._active_turn.planned_sentences.append(sentence)
            return idx
        return 0

    def finish_generation(self) -> None:
        turn = self._active_turn
        if not turn:
            return
        turn.generated = True
        if not turn.require_ack or len(turn.acked_indices) == len(turn.planned_sentences):
            self.finalize_active_turn()

    def unplayed(self) -> list[str]:
        turn = self._active_turn
        if not turn:
            return []
        return [line for i, line in enumerate(turn.planned_sentences) if i not in turn.acked_indices]

    def ack_sentence(self, turn_uid: str, sentence_index: int, spoken_text: str = "") -> bool:
        """只接受当前轮次内已规划句子的首次播放回执。"""
        if self._active_turn and self._active_turn.turn_uid == turn_uid:
            turn = self._active_turn
            if not 0 <= sentence_index < len(turn.planned_sentences) or sentence_index in turn.acked_indices:
                return False
            turn.acked_indices.add(sentence_index)
            if spoken_text:
                self._active_turn.acked_texts[int(sentence_index)] = spoken_text
            if turn.generated and len(turn.acked_indices) == len(turn.planned_sentences):
                self.finalize_active_turn()
            return True

        # 若该 turn 已被写入 DB 且未被打断，无需改动
        return False

    def interrupt_active_turn(self, *, deferred_writes: list | None = None) -> dict[str, Any] | None:
        """主驾开口打断时调用：立即按最后一条 sentence_ack 截断记忆！"""
        if not self._active_turn or self._active_turn.finalized:
            return None
        if not self._active_turn.planned_sentences:
            self._active_turn.finalized = True
            self._active_turn = None
            return None

        self._active_turn.was_interrupted = True
        return self.finalize_active_turn(deferred_writes=deferred_writes)

    def finalize_active_turn(self, *, deferred_writes: list | None = None) -> dict[str, Any] | None:
        t = self._active_turn
        if not t or t.finalized:
            return None
        t.finalized = True
        self._active_turn = None

        planned = t.planned_full_text()
        if not planned:
            return None
        spoken = t.effective_spoken_text()
        if t.require_ack and not spoken:
            return None

        self._turns.append({"role": "assistant", "content": spoken})
        if len(self._turns) > self.max_turns * 2:
            self._turns = self._turns[-(self.max_turns * 2) :]

        record = (t.turn_uid, self.trip_id, t.trip_day, planned, spoken, int(t.was_interrupted))
        if deferred_writes is None:
            self.persist_assistant_turn(record)
        else:
            deferred_writes.append(record)

        return {
            "turn_uid": t.turn_uid,
            "planned_text": planned,
            "spoken_text": spoken,
            "was_interrupted": t.was_interrupted,
        }

    def persist_assistant_turn(self, record: tuple) -> None:
        with connect_memory_db(self.db_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO dialogue_turns (
                    turn_uid, trip_id, trip_day, role, planned_text, spoken_text, was_interrupted, consolidated
                ) VALUES (?, ?, ?, 'assistant', ?, ?, ?, 0)
                """,
                record,
            )
            conn.commit()

    def get_context_messages(self, limit_messages: int = 24) -> list[dict[str, str]]:
        """返回严格 user/assistant 交替的高质量多轮上下文（自动合并连续同角色碎句，兼容所有云端中转网关并提升 Prefix Cache 命中率）。"""
        raw_slice = self._turns[-(limit_messages + 6) :]
        merged: list[dict[str, str]] = []
        for item in raw_slice:
            role = item["role"]
            content = (item.get("content") or "").strip()
            if not content:
                continue
            if merged and merged[-1]["role"] == role:
                merged[-1] = {"role": role, "content": f"{merged[-1]['content']}；{content}"}
            else:
                merged.append({"role": role, "content": content})
        while merged and merged[0]["role"] != "user":
            merged.pop(0)
        return merged[-limit_messages:]

    def fetch_unconsolidated_turns(self, limit: int = 16) -> list[dict[str, Any]]:
        with connect_memory_db(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT id, turn_uid, trip_day, created_at, role, spoken_text, was_interrupted
                FROM dialogue_turns
                WHERE trip_id = ? AND consolidated = 0
                ORDER BY id ASC
                LIMIT ?
                """,
                (self.trip_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_turns_consolidated(self, turn_ids: list[int]) -> None:
        if not turn_ids:
            return
        placeholders = ",".join("?" for _ in turn_ids)
        with connect_memory_db(self.db_path) as conn:
            conn.execute(
                f"UPDATE dialogue_turns SET consolidated = 1 WHERE id IN ({placeholders})",
                turn_ids,
            )
            conn.commit()
