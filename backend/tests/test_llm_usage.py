import asyncio
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from openai import AsyncOpenAI

from app import llm_usage as usage
from app.config import Settings, settings
from app.database import migrate_database
from app.main import app, power


@pytest.fixture(autouse=True)
def isolated_db(monkeypatch, tmp_path):
    db = tmp_path / "usage.db"
    migrate_database(db)
    monkeypatch.setattr(Settings, "db_path", property(lambda self: db))
    monkeypatch.setattr(usage, "_no_stream_options", set())
    monkeypatch.setattr(settings, "access_password", "")
    monkeypatch.setattr(power, "state", "running")


def test_cache_unknown_zero_and_deepseek():
    assert usage.token_counts(None)["total_tokens"] is None
    assert usage.token_counts({"prompt_tokens": 5})["input_cached_tokens"] is None
    counts = usage.token_counts(dict(prompt_tokens=20, completion_tokens=4, prompt_cache_hit_tokens=0,
                                     prompt_cache_miss_tokens=20, completion_cache_hit_tokens=2))
    assert counts["input_cached_tokens"] == 0
    assert counts["input_uncached_tokens"] == 20
    assert counts["output_cached_tokens"] == 2
    assert counts["total_tokens"] == 24


async def test_real_sdk_stream_final_usage_and_privacy():
    def respond(request):
        assert json.loads(request.content)["stream_options"] == {"include_usage": True}
        chunks = [
            {"choices": [{"index": 0, "delta": {"content": "private answer"}}],
             "usage": {"prompt_tokens": 12, "completion_tokens": 1}},
            {"choices": [], "usage": {
                "prompt_tokens": 12, "completion_tokens": 6, "total_tokens": 18,
                "prompt_tokens_details": {"cached_tokens": 9},
                "completion_tokens_details": {"reasoning_tokens": 3, "cached_tokens": 2},
                "cache_creation_input_tokens": 1,
            }},
        ]
        body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as hc:
        client = AsyncOpenAI(http_client=hc, api_key="private-key", base_url="https://example.test/v1")
        options = dict(model="m", stream=True, messages=[{"role": "user", "content": "private prompt"}])
        chunks = [item async for item in usage.stream_chat(
            client, options, timeout=1, task="vision", route="cloud",
            base_url="https://user:private@example.test/private-path?key=private",
        )]
    assert len(chunks) == 1
    data = await usage.usage_report(1, 1)
    assert "private" not in json.dumps(data)
    row, = data["recent"]
    assert (row["task"], row["host"], row["status"]) == ("vision", "example.test", "success")
    assert row["first_token_ms"] is not None
    assert row["input_uncached_tokens"] == 3
    assert row["cache_write_tokens"] == 1
    assert row["output_cached_tokens"] == 2
    assert row["reasoning_tokens"] == 3
    assert data["summary"]["total_tokens"] == 18
    assert data["summary"]["cache_hit_percent"] == 75


async def test_retry_and_early_close():
    async def stream():
        yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="ok"))])

    client = Mock()
    create = client.chat.completions.create = AsyncMock(side_effect=[
        ValueError("400 unsupported stream_options secret"), stream(), stream()
    ])
    options = dict(task="chat", route="offline", base_url="http://localhost", timeout=1)
    kwargs = dict(model="m", stream=True, reasoning_effort="none")
    first = usage.stream_chat(client, kwargs, no_reasoning_models=set(), **options)
    await anext(first)
    await first.aclose()
    assert len([chunk async for chunk in usage.stream_chat(client, kwargs, **options)]) == 1
    assert ["stream_options" in c.kwargs for c in create.await_args_list] == [True, False, False]
    assert all("reasoning_effort" in c.kwargs for c in create.await_args_list)
    data = await usage.usage_report(1, 10)
    assert "secret" not in json.dumps(data)
    assert [r["status"] for r in data["recent"]] == ["success", "cancelled", "error"]
    assert data["summary"]["total_tokens"] is None
    assert data["summary"]["reported_calls"] == 0


async def test_timeout_after_content_never_replays():
    async def chunks():
        yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="hi"))])
        await asyncio.sleep(1)

    client = Mock()
    client.chat.completions.create = AsyncMock(return_value=chunks())
    stream = usage.stream_chat(client, dict(model="m", stream=True), task="chat", route="cloud",
                               base_url="https://example.test", timeout=1, chunk_timeout=0.01)
    await anext(stream)
    with pytest.raises(TimeoutError):
        await anext(stream)
    client.chat.completions.create.assert_awaited_once()
    data = await usage.usage_report(1, 1)
    assert data["recent"][0]["error_type"] == "TimeoutError"


async def test_cloud_failure_and_offline_reply_are_separate_attempts(monkeypatch):
    from app.blackboard import WorldStateBlackboard
    from app.brain.fast_brain import FastBrain
    from app.brain.llm_router import ResolvedLLMEndpoint

    async def reply():
        delta = SimpleNamespace(content="[calm]好呀。", tool_calls=None)
        yield SimpleNamespace(choices=[SimpleNamespace(delta=delta)])
        yield SimpleNamespace(choices=[], usage=dict(prompt_tokens=7, completion_tokens=2))

    router = Mock()
    router.resolve_cloud_endpoint.return_value = ResolvedLLMEndpoint(
        "chat", "https://example.test/v1", "test", "remote", "test", False, False, False, 1
    )
    router.resolve_local_endpoint.return_value = ResolvedLLMEndpoint(
        "chat", "http://localhost/v1", "test", "local", "test", True, False, False, 1
    )
    brain = FastBrain(None, None, None, llm_router=router)
    brain._resolved_local_model = "local"
    monkeypatch.setattr(brain, "_get_http_client", Mock())
    client = Mock()
    client.chat.completions.create = AsyncMock(side_effect=[TimeoutError(), reply()])
    monkeypatch.setattr("app.brain.fast_brain.AsyncOpenAI", Mock(return_value=client))
    result = [item async for item in brain.stream_reply("聊聊海边吧。", WorldStateBlackboard(), [], {})]
    assert result == [("好呀。", "local_ollama_local")]
    data = await usage.usage_report(1, 5)
    assert [(row["route"], row["status"]) for row in data["recent"]] == [
        ("offline", "success"), ("cloud", "error"),
    ]
    assert data["summary"]["total_tokens"] == 9


async def test_writer_unavailable_does_not_break_inference(monkeypatch):
    monkeypatch.setattr(usage._writer, "submit", Mock(side_effect=RuntimeError()))
    response = SimpleNamespace(usage=None)
    client = Mock()
    client.chat.completions.create = AsyncMock(return_value=response)
    result = await usage.complete_chat(client, {"model": "m"}, task="test", route="local",
                                       base_url="http://localhost")
    assert result is response


async def test_api_groups_time_window_and_weighted_hit_rate():
    client = Mock()
    client.post = AsyncMock(return_value=httpx.Response(200, json=dict(prompt_eval_count=100, eval_count=5)))
    await usage.post_ollama(client, "http://localhost/api/chat", json={"model": "qwen"})
    client.chat.completions.create = AsyncMock(side_effect=[
        SimpleNamespace(usage=dict(prompt_tokens=10, completion_tokens=1, prompt_cache_hit_tokens=9)),
        SimpleNamespace(usage=dict(prompt_tokens=40, completion_tokens=2, prompt_cache_hit_tokens=1)),
        SimpleNamespace(usage=None),
    ])
    for _ in range(3):
        await usage.complete_chat(client, {"model": "m"}, task="background", route="cloud",
                                  base_url="https://example.test")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as http:
        data = (await http.get("/api/llm/usage?days=7&limit=2")).json()
        assert data["ok"] and len(data["recent"]) == 2
        summary = data["summary"]
        assert (summary["calls"], summary["reported_calls"], summary["total_tokens"]) == (4, 3, 158)
        assert summary["cache_hit_percent"] == 20
        assert [(g["task"], g["calls"]) for g in data["groups"]] == [("background", 3), ("scout", 1)]
        assert data["groups"][1]["cache_hit_percent"] is None
        with closing(sqlite3.connect(settings.db_path)) as conn, conn:
            conn.execute("UPDATE llm_usage SET started_at_ms=1 WHERE task='scout'")
        assert (await http.get("/api/llm/usage?days=1")).json()["summary"]["calls"] == 3
        assert (await http.get("/api/llm/usage?days=0")).json()["summary"]["calls"] == 4
        assert (await http.get("/api/llm/usage?limit=201")).status_code == 422
