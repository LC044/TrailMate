from unittest.mock import AsyncMock, Mock

import pytest

from app.brain.companion_identity import CompanionProfileStore
from app.brain.cockpit_tools import AVATAR_CATALOG, PERSONALITY_CATALOG
from app.brain.expression import STATES, expression_command, custom_command
from app.main import TrailMateOrchestrator
from app.memory import WorkingMemory, ensure_trip
from app.tts.tts_router import VOICE_PRESET_MAP


def test_local_commands():
    for key, preset in STATES.items():
        assert expression_command("小豆，切换到" + preset.label + "模式。", "小豆") == key
        assert preset.avatar in AVATAR_CATALOG and preset.voice in VOICE_PRESET_MAP
        assert preset.personality in PERSONALITY_CATALOG
    assert expression_command("傻妞，表情状态，调皮！", "小豆") == "playful"
    assert expression_command("我今天很伤心", "小豆") is None
    assert expression_command("恢复自动表情", "小豆") == "auto"
    parse = lambda text: custom_command(text, "小豆", AVATAR_CATALOG, PERSONALITY_CATALOG)
    assert parse("形象换成小春，声音用晓晓，性格温柔") == {
        "avatar": "haru", "voice": "xiaoxiao", "personality": "gentle_healing"}
    assert parse("切换形象为小春") == {"avatar": "haru"}
    assert parse("换成晓晓") == {"voice": "xiaoxiao"}
    assert not parse("声音换成晓晓再拍张照")
    assert not parse("她的性格温柔")


@pytest.mark.asyncio
async def test_state_roundtrip_and_voice_pipeline(tmp_path, monkeypatch):
    # No synthesis is needed for the mocked playback sink.
    monkeypatch.setattr("app.tts.tts_router.TTSRouter._init_sherpa_tts", lambda self: None)
    path = tmp_path / "companion.json"
    monkeypatch.setattr(TrailMateOrchestrator, "companion_profile_path", property(lambda self: path))
    app = TrailMateOrchestrator()
    app.broadcast = AsyncMock()
    app.clients = {Mock()}
    db = tmp_path / "dialogue.db"
    ensure_trip(db, "demo")
    app.working_memory = WorkingMemory(db, "demo")
    app._stream_sentence_to_hud = AsyncMock()
    monkeypatch.setattr(app, "_sync_blackboard", lambda: {})
    app.blackboard.cognitive_load = "low"
    app.tts.set_voice_preset("yunxi")
    await app.submit_dialogue("切换到温柔模式", from_voice=True)
    await app._speak_task
    assert app.expression == "gentle" and app.active_avatar_id == "haru"
    assert app.tts.voice_preset == "xiaoxiao"
    assert app._stream_sentence_to_hud.await_args.args[2] == STATES["gentle"].line
    assert CompanionProfileStore(path).get()["expression"] == "gentle"
    restored = TrailMateOrchestrator()
    assert restored.active_avatar_id == "haru" and restored.tts.voice_preset == "xiaoxiao"
    restored.blackboard.cognitive_load = "low"
    assert "冷酷" in await restored._appearance_command("表情状态选择")
    assert await restored._appearance_command("冷酷") == STATES["cool"].line
    assert await restored._appearance_command("温柔") is None
    await restored.switch_expression("auto")
    assert restored.tts.voice_preset == "yunxi"
    await restored._appearance_command("形象换成小春，声音用晓晓，性格搞笑")
    assert restored.expression == "auto"
    assert restored.companion_personality == "witty_roast"
    assert restored.tts.voice_preset == "xiaoxiao"
    assert restored.active_avatar_id == "haru"


@pytest.mark.asyncio
async def test_expression_picker_and_explicit_personality(tmp_path, monkeypatch):
    from app.brain.expression import STYLES
    from app.brain.presence import CARDS
    from app.main import expression_options

    monkeypatch.setattr("app.tts.tts_router.TTSRouter._init_sherpa_tts", lambda self: None)
    monkeypatch.setattr(TrailMateOrchestrator, "companion_profile_path", property(lambda self: tmp_path / "profile.json"))
    app = TrailMateOrchestrator()
    app.broadcast = AsyncMock()
    assert set(STYLES) == set(STATES)
    assert {s.personality for s in STATES.values()} == set(CARDS)
    assert all(item["style"] for item in await expression_options())
    app.blackboard.cognitive_load = "high"
    assert "路况" in await app._appearance_command("表情状态选择")
    app.broadcast.assert_not_awaited()
    app.blackboard.cognitive_load = "low"
    await app._appearance_command("表情状态选择")
    app.broadcast.assert_awaited_with({"type": "expression_picker"})
    await app._appearance_command("豪爽")
    state = app.current_prompt_state()
    assert state["male_buddy_mode"] and state["personality"] == "buddy"
    assert state["expression_style"] == STYLES["buddy"]
    await app._appearance_command("表情状态，冷酷")
    assert app.tts.voice_preset == "yunxi"
    assert not app.current_prompt_state()["male_buddy_mode"]
    assert app.companion_personality == "calm_veteran"
    await app.handle_cockpit_tool("switch_companion_personality", {"auto_moss_hazard": True})
    assert app.expression == "cool"
    await app._appearance_command("人格换成直爽搭档")
    assert app.expression == "auto" and app.companion_personality == "buddy"
    await app.handle_cockpit_tool("switch_companion_personality", {"personality":"moss_scifi"})
    await app.handle_cockpit_tool("switch_companion_personality", {"personality":"buddy"})
    assert not app.current_prompt_state()["moss_mode"]


@pytest.mark.asyncio
async def test_mao_expression_pin_and_restore(tmp_path, monkeypatch):
    monkeypatch.setattr("app.tts.tts_router.TTSRouter._init_sherpa_tts", lambda self: None)
    path = tmp_path / "profile.json"
    monkeypatch.setattr(TrailMateOrchestrator, "companion_profile_path", property(lambda self: path))
    app = TrailMateOrchestrator()
    app.broadcast = AsyncMock()
    app.blackboard.cognitive_load = "low"
    app.active_avatar_id = "haru"
    await app._appearance_command("星瞳，表情状态选择")
    await app._appearance_command("害羞")
    assert app.active_avatar_id == "mao_pro" and app.expression == "shy"
    assert app.get_companion_identity()["mao_expression"]
    restored = TrailMateOrchestrator()
    restored.broadcast = AsyncMock()
    assert restored.active_avatar_id == "mao_pro" and restored.expression == "shy"
    for key, preset in STATES.items():
        await restored.switch_expression(key)
        assert restored.active_avatar_id == "mao_pro"
        assert restored.companion_personality == preset.personality
    await restored.switch_expression("sad", mao=False)
    assert restored.active_avatar_id == STATES["sad"].avatar
    await restored.switch_expression("shy", mao=True)
    await restored.switch_expression("auto")
    assert restored.active_avatar_id == "haru"
    assert not restored.get_companion_identity()["mao_expression"]
