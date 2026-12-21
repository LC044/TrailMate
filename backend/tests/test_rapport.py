from app.blackboard import WorldStateBlackboard
from app.brain.companion import TripCompanion
from app.brain.rapport import companion_context
from app.memory import ensure_trip
from app.memory.recall_engine import MemoryRecallEngine


def test_trip_scoped_callbacks_and_revocation(tmp_path):
    db = tmp_path / "drive.db"
    for trip in ("a", "b"):
        ensure_trip(db, trip)
    r = TripCompanion(db, "a").rapport
    r.observe("咱们把馒头叫作镇纸", 2)
    assert "镇纸" in r.context("馒头真硬", 2)
    assert "镇纸" not in r.context("馒头真硬", 1)
    assert "镇纸" not in r.context("馒头真硬，我好难过", 2)
    assert "镇纸" not in r.context("刚才急弯，馒头掉了", 2)
    assert "镇纸" not in TripCompanion(db, "b").rapport.context("馒头", 2)
    r.heard("镇纸可真硬", 2)
    r = TripCompanion(db, "a").rapport
    assert "镇纸" not in r.context("馒头真硬", 3)
    assert "镇纸" in r.context("还记得馒头的外号吗", 3)
    assert "镇纸" in r.context("馒头真硬", 4)
    r.observe("别再拿镇纸开玩笑了", 4)
    r = TripCompanion(db, "a").rapport
    assert "镇纸" not in r.context("馒头真硬", 6)
    recall = MemoryRecallEngine(db, "a")
    recall.upsert_companion_memory("inside_joke", "dup", "这馒头叫镇纸", 2)
    assert not recall.recall_for_turn("馒头", 6, 0, "", joke_filter=r.allows)["inside_jokes"]


def test_correction_and_rapport(tmp_path):
    db = tmp_path / "drive.db"
    ensure_trip(db, "a")
    r = TripCompanion(db, "a").rapport
    r.observe("我把保温杯叫作小火山", 1)
    r.observe("说反了，咱们把保温杯叫作小橘灯", 2)
    r.observe("以后我吐槽的时候听我说就好，别给建议", 2)
    r.observe("这句好笑", 2)
    r.observe("这个梗我喜欢", 3)
    r = TripCompanion(db, "a").rapport
    msg = r.context("保温杯叫什么", 3)
    assert r.known_name_question("这趟行程你还记得我给保温杯起的最后一个名字吗？", 3)
    assert not r.known_name_question("提醒我给保温杯起个名字", 3)
    assert not r.known_name_question("还记得我给保温杯起的外号吗？", 1)
    assert "小火山" not in msg and "小橘灯" in msg and "不劝解" in msg and "轻松接梗" in msg
    assert not r.allows("小火山")
    r.observe("以后别开玩笑了", 3)
    assert "轻松接梗" not in r.context("听我说", 3)
    assert not r.allows("普通老梗")
    bb = WorldStateBlackboard(trip_day=3)
    assert "街巷" in companion_context(r, "你好", bb, "lively_cute")
    assert "街巷" not in companion_context(r, "你好", bb, "lively_cute", True)
    bb.cognitive_load = "high"
    assert not companion_context(r, "你好", bb, "lively_cute")


def test_listening_repair_is_specific_to_local_tone():
    from app.brain.conversation import check_short_reply

    text = "忙了三小时，拍的片子全糊了。"
    assert "三小时" in check_short_reply(text, "太搞笑了。", [])
    assert "我听着" in check_short_reply("别替他分析", "你说得对。", [])
