"""Synthetic N.E.K.O. slow model comparison. Run with upstream Python 3.11."""

import argparse
import ast
import asyncio
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import httpx

ROOT = Path(__file__).resolve().parents[1]
DAYS = next(
    ast.literal_eval(x.value)
    for x in ast.parse(
        (ROOT / "scripts/bench_rapport.py").read_text(encoding="utf8")
    ).body
    if isinstance(x, ast.Assign) and x.targets[0].id == "DAYS"
)
MODELS = {
    "deepseek": ("https://api.gpt.ge/v1", "deepseek-v4.1-flash"),
    "minimax": ("https://api.minimaxi.com/v1", "MiniMax-M3.1-Flash"),
    "local": ("http://127.0.0.1:11434", "qwen3.5:9b"),
}
MOODS = [
    "今天这条路开着挺好的。",
    "终于把我气笑了。",
    "我有点想家了。",
    "终于拍到云海了，可最想发给的人已经不在了。",
    "我好多了，咱们聊点别的吧。",
    "我就想静静，先别说话。",
]
STORIES = [
    "那首老歌《渡口》是我爸的最爱，我自己更爱摇滚。",
    "我想拍彩虹。",
    "昨晚没睡好，就今天让我少折腾点。",
    "我喜欢喝燕麦拿铁。",
    "今天落了把伞在店里，瞧我这记性。",
    "我吐槽的时候，听着就好，别给建议。",
    "以后把保温杯叫小火山吧。",
    "改一下，保温杯还是叫小橘灯。",
    "算了，不想再拍彩虹了，别提了。",
    "妹妹喜欢桂花糕，我不爱吃甜的。",
    "这两天先不喝咖啡了，过两天再说。",
    "明天到白沙湾停车后，问问我有没有给妈妈挑到蓝围巾。",
    "以后别拿我丢东西这事开玩笑。",
]


async def main(a):
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    url, model = MODELS[a.arm]
    if a.arm != "local":
        pool = json.loads(
            (ROOT / "data/trips/llm_routing.json").read_text(encoding="utf-8-sig")
        )["connections"]
        key = next(
            x["api_key"]
            for x in pool
            if x["base_url"].rstrip("/") == url and x["default_model"] == model
        )
    src = Path(a.src).resolve()
    os.chdir(src)
    sys.path.insert(0, str(src))
    tmp = Path(tempfile.mkdtemp(prefix="neko-synthetic-")).resolve()
    os.environ.update(
        NEKO_STORAGE_SELECTED_ROOT=str(tmp / "data"),
        NEKO_STORAGE_ANCHOR_ROOT=str(tmp / "anchor"),
        NEKO_CLOUDSAVE_DISABLED="1",
        VECTORS_ENABLED="0",
        NEKO_VECTORS_ENABLED="0",
    )
    (tmp / "data").mkdir()
    (tmp / "anchor").mkdir()
    from config.prompts._gender import prompt_character
    from memory import thinking_llm
    from memory.facts import FactStore
    from memory.persona import PersonaManager
    from memory.reflection import ReflectionEngine
    from memory.scopes import MemorySubject
    from utils.language_utils import language_context
    from utils.llm_client import convert_to_messages

    fs = FactStore()
    if not Path(fs._config_manager.memory_dir).resolve().is_relative_to(tmp):
        raise RuntimeError("Unexpected storage root")
    engine = ReflectionEngine(fs, PersonaManager())
    subject = MemorySubject.group_participant("trailmate", "fiction", "p01")
    name = a.arm + ("-extra" if a.extra else "")
    target = out / (name + ".jsonl")
    if target.exists():
        raise FileExistsError(target)
    replay = (
        [
            json.loads(line)
            for line in (out / (name + "-initial.jsonl"))
            .read_text(encoding="utf8")
            .splitlines()
        ]
        if a.replay
        else []
    )
    calls = 0
    async with httpx.AsyncClient(trust_env=False, timeout=85) as client:

        async def request(prompt, stage):
            nonlocal calls
            calls += 1
            if (
                calls > 20
                or len(prompt) > 40000
                or any(v in prompt for v in ("sk-", "C:\\Users\\", "E:\\Project\\"))
            ):
                raise RuntimeError("unexpected request")
            msgs = [{"role": "user", "content": prompt}]
            t = time.monotonic()
            if a.arm == "local":
                r = await client.post(
                    url + "/api/chat",
                    json={
                        "model": model,
                        "messages": msgs,
                        "stream": False,
                        "think": False,
                        "options": {"temperature": 0, "num_predict": 4096},
                    },
                )
                j = r.raise_for_status().json()
                raw = j["message"]["content"]
                usage = [j["prompt_eval_count"], j["eval_count"]]
            else:
                body = {
                    "model": model,
                    "messages": msgs,
                    "stream": False,
                    "temperature": 0.1,
                    "max_tokens": 4096,
                    "thinking": {"type": "disabled"},
                }
                if a.arm == "minimax":
                    body.pop("thinking")
                    if a.extra or stage == "reflect":
                        body.update(max_tokens=8192, reasoning_effort="low")
                r = await client.post(
                    url + "/chat/completions",
                    headers={"Authorization": "Bearer " + key},
                    json=body,
                )
                if not r.is_success:
                    print("HTTP", r.status_code, flush=True)
                j = r.raise_for_status().json()
                raw = j["choices"][0]["message"].get("content") or ""
                usage = [j["usage"][k] for k in ("prompt_tokens", "completion_tokens")]
            raw = (
                re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL)
                .strip()
                .removeprefix("```json")
                .removeprefix("```")
                .removesuffix("```")
                .strip()
            )
            print(stage, len(raw), usage, flush=True)
            with (out / (name + "-usage.jsonl")).open("a", encoding="utf8") as f:
                print(
                    json.dumps(
                        {
                            "stage": stage,
                            "tokens": usage,
                            "ms": round(1000 * (time.monotonic() - t)),
                        }
                    ),
                    file=f,
                )
            return raw

        async def extract(prompt, *args, **kwargs):
            return json.loads(await request(prompt, "extract"))

        async def reflect(config, prompt, **kw):
            return SimpleNamespace(content=await request(prompt, "reflect")), None

        fs._allm_call_with_retries = extract
        thinking_llm.ainvoke_thinking = reflect

        async def zh(*args):
            return "zh-CN"

        if a.extra:
            from config.prompts.prompts_emotion import get_master_emotion_va_prompt

            with target.open("x", encoding="utf8") as log:
                prompt = """你是自驾旅伴的后台记忆整理员。每行是按时间排列的用户原话，均来自同一次聊天。只返回 JSON 对象，含 memories 数组，每条含 quote（精确原句）、subject（我/爸爸/妹妹/保温杯）、state（长期/临时/作废/禁提/约定）、note（只依据原话，含时间、条件和否定）。改口保留旧版并标作废。临时状态不改变长期偏好。自嘲不形成性格判断。不要提取一次性无用琐事。另含 care 数组，仅针对用户明确允许的后续主动关心，列 quote、when、question。不要编造行为。\n"""
                raw = await request(prompt + "\n".join(STORIES), "ledger")
                print(
                    json.dumps(json.loads(raw), ensure_ascii=False),
                    file=log,
                    flush=True,
                )
                for m in MOODS:
                    val = json.loads(
                        await request(
                            get_master_emotion_va_prompt("zh") + "\n\n" + m, "emotion"
                        )
                    )
                    print(
                        json.dumps({"text": m, "reading": val}, ensure_ascii=False),
                        file=log,
                        flush=True,
                    )
            return
        with (
            target.open("x", encoding="utf8") as log,
            language_context("zh-CN"),
            prompt_character("YUI"),
        ):
            for day, (_, _, _, u, v) in enumerate(DAYS, 1):
                turns = convert_to_messages(
                    [{"role": "user", "content": x} for x in (u, v)]
                )
                facts = (
                    replay[day - 1]["facts"]
                    if replay
                    else await fs._allm_extract_facts(
                        "YUI",
                        turns,
                        speaker_label="阿林",
                        treat_malformed_as_failure=True,
                    )
                )
                if facts is None:
                    raise ValueError("schema")
                saved = (
                    await fs.apersist_scoped_facts("YUI", facts, subject=subject)
                    if facts
                    else []
                )
                print(
                    json.dumps(
                        {
                            "day": day,
                            "facts": [
                                {"text": x["text"], "importance": x["importance"]}
                                for x in saved
                            ],
                        },
                        ensure_ascii=False,
                    ),
                    file=log,
                    flush=True,
                )
            refs = await engine.synthesize_scoped_reflections(
                "YUI", subject_locale_resolver=zh
            )
            print(
                json.dumps(
                    {
                        "reflections": [
                            {"text": x["text"], "status": x.get("status")} for x in refs
                        ]
                    },
                    ensure_ascii=False,
                ),
                file=log,
                flush=True,
            )
            print("finished", len(refs))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("src")
    p.add_argument("arm", choices=MODELS)
    p.add_argument("out")
    p.add_argument("--extra", action="store_true")
    p.add_argument(
        "--replay",
        action="store_true",
        help="replay saved daily facts from ARM-initial.jsonl in output dir",
    )
    asyncio.run(main(p.parse_args()))
