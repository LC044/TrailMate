"""Per-request inference accounting. Only metadata and numeric counters reach SQLite."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from typing import Any
from urllib.parse import urlsplit

from .config import settings

logger = logging.getLogger(__name__)
_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="llm-usage")
_no_stream_options: set[tuple[str, str]] = set()


def _field(obj: Any, key: str) -> Any:
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def _count(obj: Any, *keys: str) -> int | None:
    for key in keys:
        value = _field(obj, key)
        if type(value) is int and 0 <= value < 2**63:
            return value
    return None


def token_counts(usage: Any) -> dict[str, int | None]:
    """Normalize OpenAI-compatible usage and native Ollama counts. Preserve unknowns."""
    inputs = _count(usage, "prompt_tokens", "input_tokens", "prompt_eval_count")
    outputs = _count(usage, "completion_tokens", "output_tokens", "eval_count")
    total = _count(usage, "total_tokens")
    prompt = _field(usage, "prompt_tokens_details") or _field(usage, "input_tokens_details")
    completion = _field(usage, "completion_tokens_details") or _field(usage, "output_tokens_details")
    hit = _count(usage, "prompt_cache_hit_tokens", "cache_read_input_tokens", "input_cached_tokens", "cached_tokens")
    if hit is None:
        hit = _count(prompt, "cached_tokens")
    miss = _count(usage, "prompt_cache_miss_tokens", "input_uncached_tokens")
    if inputs is None and hit is not None and miss is not None:
        inputs = hit + miss
    if inputs is not None:
        if miss is None and hit is not None and hit <= inputs:
            miss = inputs - hit
        if hit is None and miss is not None and miss <= inputs:
            hit = inputs - miss
    if total is None and inputs is not None and outputs is not None:
        total = inputs + outputs
    output_hit = _count(completion, "cached_tokens")
    written = _count(usage, "cache_creation_input_tokens", "cache_write_tokens")
    return {
        "input_tokens": inputs, "output_tokens": outputs, "total_tokens": total,
        "input_cached_tokens": hit, "input_uncached_tokens": miss,
        "output_cached_tokens": output_hit if output_hit is not None else _count(
            usage, "completion_cache_hit_tokens", "output_cached_tokens"
        ),
        "cache_write_tokens": written if written is not None else _count(prompt, "cache_write_tokens"),
        "reasoning_tokens": _count(completion, "reasoning_tokens"),
    }


def _insert(path, row: dict) -> None:
    try:
        with closing(sqlite3.connect(path, timeout=3)) as conn, conn:
            columns = ", ".join(row)
            placeholders = ", ".join("?" for _ in row)
            conn.execute(f"INSERT INTO llm_usage ({columns}) VALUES ({placeholders})", tuple(row.values()))
    except Exception:
        logger.warning("llm_usage_write_failed", exc_info=True)


def record_agent_attempt(path, endpoint, online, started, status, usage=None, error_type=None):
    """Accept only bounded metadata from the private worker pipe."""
    tick, wall = started
    row = dict(started_at_ms=wall,task="background" if online else "offline",
               route="agent_cloud" if online else "agent_local",host=urlsplit(endpoint["base_url"]).hostname or "",
               model=endpoint["model"],streaming=False,status=status,
               duration_ms=int((time.monotonic()-tick)*1000),error_type=error_type)
    row.update(token_counts(usage or {}))
    _writer.submit(_insert,path,row)


@contextmanager
def _attempt(task: str, route: str, base_url: str, model: str, streaming: bool = False):
    started = time.monotonic()
    row = dict(started_at_ms=time.time_ns() // 1_000_000, task=task, route=route,
               model=model, streaming=streaming, status="success", first_token_ms=None)
    try:
        yield row
    except (GeneratorExit, asyncio.CancelledError):
        row["status"] = "cancelled"
        raise
    except Exception as exc:
        row.update(status="error", error_type=type(exc).__name__)
        raise
    finally:
        try:
            row["duration_ms"] = int((time.monotonic() - started) * 1000)
            row["host"] = urlsplit(base_url).hostname or ""
            _writer.submit(_insert, settings.db_path, row)
        except Exception:
            logger.warning("llm_usage_enqueue_failed", exc_info=True)


async def complete_chat(client, kwargs: dict, *, task: str, route: str, base_url: str):
    with _attempt(task, route, base_url, kwargs["model"]) as row:
        response = await client.chat.completions.create(**kwargs)
        row.update(token_counts(getattr(response, "usage", None)))
        return response


async def post_ollama(client, url: str, **kwargs):
    """Run inside the scout's preemptible task so skipped frames never count as requests."""
    model = kwargs.get("json", {}).get("model", "")
    with _attempt("scout", "local", url, model) as row:
        response = await client.post(url, **kwargs)
        if response.status_code != 200:
            row.update(status="error", error_type=f"HTTP_{response.status_code}")
        else:
            row.update(token_counts(response.json()))
        return response


async def stream_chat(client, kwargs: dict, *, task: str, route: str, base_url: str,
                      timeout: float, chunk_timeout: float = 6.0,
                      no_reasoning_models: set[str] | None = None) -> AsyncIterator[Any]:
    """Capture the final usage-only chunk and count each rejected request separately."""
    model = kwargs["model"]
    endpoint = (base_url, model)
    options = kwargs.copy()
    if endpoint not in _no_stream_options:
        options["stream_options"] = {"include_usage": True}
    retry_without_usage = False
    while True:
        stream = None
        started = time.monotonic()
        try:
            with _attempt(task, route, base_url, model, streaming=True) as row:
                stream = await asyncio.wait_for(client.chat.completions.create(**options), timeout)
                if retry_without_usage:
                    _no_stream_options.add(endpoint)
                try:
                    iterator = aiter(stream)
                    wait = timeout
                    while True:
                        try:
                            chunk = await asyncio.wait_for(anext(iterator), wait)
                        except StopAsyncIteration:
                            return
                        wait = chunk_timeout
                        usage = getattr(chunk, "usage", None)
                        if usage is not None:
                            # Streaming counters are cumulative snapshots, never add them together.
                            row.update({k: v for k, v in token_counts(usage).items() if v is not None})
                        if not chunk.choices:
                            continue
                        delta = chunk.choices[0].delta
                        if row["first_token_ms"] is None and (getattr(delta, "content", None)
                                                              or getattr(delta, "tool_calls", None)):
                            row["first_token_ms"] = int((time.monotonic() - started) * 1000)
                        yield chunk
                finally:
                    if hasattr(stream, "close"):
                        await stream.close()
                    elif hasattr(stream, "aclose"):
                        await stream.aclose()
        except Exception as exc:
            # Never replay an accepted stream, even if the provider fails halfway through.
            message = str(exc).lower()
            status = getattr(exc, "status_code", None)
            if stream is not None or not (status in (400, 422) or message.startswith(("400", "422"))):
                raise
            if "stream_options" in options and ("stream_options" in message or "include_usage" in message):
                options.pop("stream_options")
                retry_without_usage = True
            elif "reasoning_effort" in options and no_reasoning_models is not None:
                options.pop("reasoning_effort")
                no_reasoning_models.add(model)
            else:
                raise


_SUMS = ", ".join(f"SUM({field}) AS {field}" for field in token_counts(None))
_METRICS = f"""
    COUNT(*) AS calls, COUNT(total_tokens) AS reported_calls,
    COUNT(CASE WHEN status='error' THEN 1 END) AS errors,
    COUNT(CASE WHEN status='cancelled' THEN 1 END) AS cancelled,
    ROUND(AVG(duration_ms)) AS avg_duration_ms, ROUND(AVG(first_token_ms)) AS avg_first_token_ms,
    ROUND(100.0 * SUM(CASE WHEN input_uncached_tokens IS NOT NULL THEN input_cached_tokens END) /
          NULLIF(SUM(input_cached_tokens + input_uncached_tokens), 0), 1) AS cache_hit_percent,
    {_SUMS}
"""


def _report(path, days: int, limit: int) -> dict:
    since = time.time_ns() // 1_000_000 - days * 86_400_000 if days else 0
    window = "FROM llm_usage WHERE started_at_ms >= ?"
    with closing(sqlite3.connect(path)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        summary = conn.execute(f"SELECT {_METRICS} {window}", (since,)).fetchone()
        groups = conn.execute(f"""
            SELECT task, route, host, model, {_METRICS} {window}
            GROUP BY task, route, host, model ORDER BY calls DESC, model, task
        """, (since,)).fetchall()
        recent = conn.execute(f"""
            SELECT * {window} ORDER BY started_at_ms DESC, id DESC LIMIT ?
        """, (since, limit)).fetchall()
    return dict(summary=dict(summary), groups=list(map(dict, groups)), recent=list(map(dict, recent)))


async def usage_report(days: int, limit: int) -> dict:
    # Queue behind pending writes, including calls that completed just before a manual refresh.
    return await asyncio.wrap_future(_writer.submit(_report, settings.db_path, days, limit))
