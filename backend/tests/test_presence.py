"""Seven simulated days, no model or peripherals needed."""

from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.presence import CARDS
from app.brain.rapport import companion_context
from app.memory import TimelineService, WorkingMemory, ensure_trip


def test_personality_and_mood(tmp_path):
    db = tmp_path / "trip.db"
    ensure_trip(db, "A")
    buddy = TripCompanion(db, "A")
    bb = WorldStateBlackboard(cognitive_load="low")
    r = buddy.rapport
    question = "我终于等到日出了"
    prompts = [companion_context(r, question, bb, name) for name in CARDS]
    assert len(set(prompts)) == len(CARDS)
    for card, prompt in zip(CARDS.values(), prompts, strict=True):
        assert card.joy in prompt
    assert "示例" not in companion_context(r, question, bb, "buddy", True)
    assert "示例" not in companion_context(
        r, question, bb, "buddy", conversational=False
    )
    buddy.listen("好难过", bb, "neutral", 10)
    buddy.listen("接个梗", bb, "neutral", 22)
    assert r.presence.tone("excited", 23) == "care"
    assert r.presence.tone("warn", 23) == "warn"
    assert r.presence.current(911) == "calm"
    assert buddy.listen("算了，不说了", bb, "neutral", 950) == "好。"
    assert buddy.offer(bb, 1000) is None
    bb.cognitive_load = "high"
    assert not companion_context(r, question, bb, "buddy")
    assert buddy.offer(bb, 2000) is None


def test_seven_days(tmp_path):
    db = tmp_path / "trip.db"
    for trip in ("A", "B"):
        ensure_trip(db, trip)
    history = WorkingMemory(db, "A")
    timeline = TimelineService(db, "A")
    bb = WorldStateBlackboard(cognitive_load="low", current_section="彩虹路")
    for day in range(1, 8):
        buddy = TripCompanion(db, "A")
        bb.trip_day = day
        if day == 1:
            buddy.listen("开始三日明信片", bb, "neutral", 1)
        if day <= 3:
            buddy.listen("我想看到彩虹", bb, "neutral", 2)
            history.append_user_turn("有点东西", day)
            history.append_user_turn("危险超车，绝了", day)
            timeline.record_event(day, "journal_snap", "海边", photo_path=f"{day}.jpg")
        buddy.reflect(day)
        r = buddy.rapport
        assert not r.presence.words["绝了"]
        if day == 3:
            assert buddy.postcard(day)["status"] == "done"
            assert len(buddy.postcard(day)["evidence"]) == 3
            assert buddy.overview(day)["reflections"][0]["days"] == 3
            assert "3天提到" in companion_context(r, "我终于拍到彩虹了", bb, "buddy")
            candidate = buddy.offer(bb, 100)
            assert "眼前" not in candidate.prompt and "照片" not in candidate.prompt
            assert buddy.offer(bb, 101).prompt == candidate.prompt
            candidate.on_heard()
            assert buddy.offer(bb, 102).prompt != candidate.prompt
            assert "有点东西" in companion_context(r, "我终于成功了", bb, "buddy")
            r.heard("有点东西", day)
        if day == 4:
            assert "有点东西" not in companion_context(r, "我终于成功了", bb, "buddy")
            timeline.record_event(
                day, "proactive_care", "视觉发现：彩虹", photo_path="rainbow.jpg"
            )
            item = buddy.offer(bb, 100)
            assert "照片记录" in item.prompt
            item.on_heard()
        if day == 5:
            assert "有点东西" in companion_context(r, "我终于成功了", bb, "buddy")
            buddy.listen("别再用有点东西了", bb, "neutral", 1)
        if day >= 6:
            assert "有点东西" not in companion_context(r, "我终于成功了", bb, "buddy")
            buddy.listen("放弃三日明信片", bb, "neutral", 2)
            assert buddy.postcard(day)["status"] == "abandoned"
    other = TripCompanion(db, "B")
    other.reflect(7)
    assert not other.rapport.presence.words
    assert not other.overview(7)["reflections"]
    assert other.postcard(7)["status"] == "idle"


def test_duration_keeps_explicit_commands():
    from app.brain.fast_brain import should_mount_cockpit_tools

    assert not should_mount_cockpit_tools("拍了一下午，照片全糊了。")
    assert should_mount_cockpit_tools("拍了一下午，照片全糊了，提醒我明天再拍")
    assert should_mount_cockpit_tools("下午拍的照片全糊了，查一下时间轴")


def test_scene_selection_and_non_events(tmp_path):
    db = tmp_path / "trip.db"
    ensure_trip(db, "A")
    buddy = TripCompanion(db, "A")
    bb = WorldStateBlackboard(cognitive_load="low")
    for character in CARDS:
        for text in ("我终于拍到山顶了", "泡面接个梗", "这趟白跑了"):
            prompt = companion_context(buddy.rapport, text, bb, character)
            assert prompt.count("语气示例") == 1 and "日出" not in prompt
    for text in ("我想看到什么？", "我想拍个照", "我想看到前车超车"):
        buddy.listen(text, bb, "neutral", 100)
    assert not buddy.rapport.presence.reflections
    bb.trip_day = 4
    assert buddy.offer(bb, 200) is None
    assert "语气示例" not in companion_context(
        buddy.rapport, "急弯终于拍到了", bb, "buddy"
    )


def test_emotional_shift_and_tool_routing(tmp_path):
    import time

    from app.brain.conversation import voice_cue
    from app.brain.fast_brain import should_mount_cockpit_tools

    db = tmp_path / "care.db"
    ensure_trip(db, "A")
    buddy = TripCompanion(db, "A")
    bb = WorldStateBlackboard(cognitive_load="low")
    now = time.monotonic()
    feeling = "刚才只是笑了一下，其实还挺难受的。"
    assert voice_cue(feeling) == "倾听"
    assert not should_mount_cockpit_tools(feeling)
    assert should_mount_cockpit_tools("我还挺难受的，帮我查一下刚才说了什么？")
    buddy.listen(feeling, bb, "neutral", now)
    for persona, card in CARDS.items():
        plan = companion_context(buddy.rapport, feeling, bb, persona)
        assert card.comfort in plan and card.style not in plan
    buddy.listen("我好多了，不过心里还是难受。", bb, "neutral", now + 1)
    assert buddy.rapport.presence.current(now + 1) == "care"
    buddy.listen("我好多了，咱们聊点别的吧。", bb, "neutral", now + 2)
    assert buddy.rapport.presence.current(now + 2) == "calm"
    buddy.listen("给我接个梗", bb, "neutral", now + 3)
    assert buddy.rapport.presence.current(now + 3) == "happy"
    assert buddy.listen("我就想静静，先别说话。", bb, "neutral", now + 4) == "好。"
    assert buddy.quiet_until >= now + 904
    assert buddy.rapport.presence.current(now + 4) == "calm"


def test_topic_change_and_no_motive_guess():
    from app.brain.conversation import check_short_reply, current_topic

    old = [{"role": "user", "content": "想念老朋友"}]
    change = {"role": "user", "content": "我好多了，咱们聊点别的吧。"}
    assert current_topic(old, change["content"]) == []
    assert current_topic([*old, change], "给闹钟接个梗") == [change]
    assert current_topic(old, "我还没缓过来") == old
    assert "呼噜" not in check_short_reply("给闹钟接个梗", "闹钟被你的呼噜吓坏了。", [])
    assert "掩饰" not in check_short_reply(
        "我笑了，其实还挺难受的。", "你在掩饰难过吧。", []
    )
