"""Offline, isolated mock_g318 replay, without emitting any voice or touching the active trip."""

from ..blackboard import WorldStateBlackboard
from .cognition import Cognition


def replay_cognition():
    engine = Cognition(None, 90)
    for n, text in enumerate(("我昨晚没睡好", "我想拍雪山", "我喜欢清淡一点")):
        engine.observe(text, 1, str(n), 100)
    bb = WorldStateBlackboard(
        trip_id="preview",
        trip_day=2,
        local_time_str="12:00",
        gps_source="mock_g318",
        continuous_driving_min=70,
        cognitive_load="high",
        network_tier="L3",
        ahead_milestones=[
            {"id": 1, "category": "viewpoint", "name": "雪山观景台", "direct_dist_km": 4},
            {"id": 2, "category": "town", "name": "前方小镇", "direct_dist_km": 9},
        ],
    )
    results = []
    for i, stage in enumerate(("急弯", "回直", "已休息", "已过观景台")):
        if i == 1:
            bb.cognitive_load = "low"
        elif i == 2:
            bb.continuous_driving_min = 5
        elif i == 3:
            bb.ahead_milestones.pop(0)
        offer = engine.select(bb, 200 + i * 90)
        results.append({"stage": stage, "line": offer.line if offer else "保持安静"})
    return results
