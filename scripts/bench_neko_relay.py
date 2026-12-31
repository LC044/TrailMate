"""Local non-streaming test relay. Only synthetic N.E.K.O. memory requests."""

import time

import httpx
import uvicorn
from fastapi import FastAPI

api = FastAPI()


@api.post("/v1/chat/completions")
async def complete(body: dict):
    assert not body.get("stream") and body["model"] == "qwen3.5:9b"
    async with httpx.AsyncClient(timeout=60, trust_env=False) as c:
        r = (
            (
                await c.post(
                    "http://127.0.0.1:11434/api/chat",
                    json={
                        "model": "qwen3.5:9b",
                        "messages": body["messages"],
                        "think": False,
                        "stream": False,
                        "options": {"temperature": 0, "num_predict": 4096},
                    },
                )
            )
            .raise_for_status()
            .json()
        )
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": body["model"],
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": r["message"]["content"]},
            }
        ],
    }


if __name__ == "__main__":
    uvicorn.run(api, host="127.0.0.1", port=49383)
