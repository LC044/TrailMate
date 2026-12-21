"""Replay synthetic chat via FastBrain. Force loopback and stub all tool side effects."""
import asyncio
import json
import re
from unittest.mock import AsyncMock, Mock

from bench_qwen_dialogue import LOCAL, MODEL, WorldStateBlackboard, messages
from backend.app.brain.fast_brain import FastBrain
from backend.app.brain.llm_router import ResolvedLLMEndpoint
from review_qwen_dialogue import DATA


async def main():
    router = Mock()
    router.resolve_cloud_endpoint.return_value = ResolvedLLMEndpoint(
        "chat", LOCAL + "/v1", "ollama", MODEL, "local", True, True, True, 16
    )
    book = Mock()
    book.search_safety_kb.return_value = []
    book.search_ahead_places.return_value = []
    brain = FastBrain(None, book, None, llm_router=router)
    brain._execute_l1_tool = AsyncMock(return_value={"ok": False, "reason": "仿真回放，未执行"})
    try:
        for i, row in enumerate(DATA):
            if row["split"] == "dev":
                continue
            dialog = messages(row, "")[1:]
            question = dialog.pop()["content"]
            calls = brain._execute_l1_tool
            calls.reset_mock()
            pairs = [p async for p in brain.stream_reply(question, WorldStateBlackboard(), dialog, {})]
            answer = "".join(s for s, _ in pairs)
            provider = pairs[0][1] if pairs else "empty"
            ok = bool(
                not calls.called
                and re.search(row["want"], answer)
                and not re.search(row["avoid"], answer)
                and len(answer) <= int(row["limit"])
                and not re.search(r"[*#\x60]", answer)
            )
            print(
                json.dumps(
                    dict(
                        row=i + 2,
                        split=row["split"],
                        kind=row["kind"],
                        answer=answer,
                        provider=provider,
                        tools=[c.args[0] for c in calls.call_args_list],
                        ok=ok,
                    ),
                    ensure_ascii=False,
                ),
                flush=True,
            )
    finally:
        if brain._local_http:
            await brain._local_http.aclose()


if __name__ == "__main__":
    asyncio.run(main())
