"""Read-only motion previews. No writes to the cabin, no inference or playback."""

from ..blackboard import WorldStateBlackboard
from .gatekeeper import AttentionGatekeeper


def motion(bb, t, speed, heading=0, night=False, fresh=True, **fields):
    tel = dict(
        fields,
        gps_source="phone_push",
        gps_fix_fresh=fresh,
        speed_kmh=speed,
        heading_deg=heading,
    )
    ctx = {
        "cruise_mode": True,
        "current_section": "自由巡航",
        "daylight_window": {"solar": {"is_night_driving": night}},
    }
    bb.update_from_sensors(tel, ctx, 0, "L3", 0, 0, 1000, now_mono=1000 + t)
    bb.local_time_str = "21:00" if night else "10:30"


def preview(cfg):
    rows = []
    for label in (
        "稳定巡航",
        "急减速",
        "连续转弯",
        "反复走停",
        "夜间行驶",
        "定位失效",
        "主驾说话",
    ):
        bb = WorldStateBlackboard()
        gate = AttentionGatekeeper(cfg, bb, None, None, None)
        gate.mark_user_active(1000)
        for t in range(81):
            speed = 100 if label in ("稳定巡航", "急减速") else 45
            if label == "急减速" and t >= 70:
                speed = max(45, 100 - 14 * (t - 69))
            if label == "反复走停":
                speed = 30 if t % 40 < 20 else 15
            motion(
                bb,
                t,
                speed,
                t * 4 if label == "连续转弯" else 0,
                label == "夜间行驶",
                label != "定位失效",
            )
        gate.input_busy = lambda label=label: label == "主驾说话"
        normal = gate.can_emit_proactive("P2", 1080)
        short = gate.can_emit_proactive("P2", 1080, kind="cruise_aside")
        result = (
            "可选普通话题" if normal else "仅允许巡航短句" if short else "不发起闲聊"
        )
        detail = gate.chat_hold(1080)
        rows.append(
            {
                "stage": label,
                "line": result + (" · " + detail if detail else ""),
                "allowed": short or normal,
            }
        )
    return rows
