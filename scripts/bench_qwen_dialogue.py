"""Run from repository root with backend/.venv/Scripts/python.exe."""
import argparse
import asyncio
import csv
import json
import re
import sys
import time
from pathlib import Path

import httpx
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app.blackboard import WorldStateBlackboard
from backend.app.brain.fast_brain import split_speech_buffer
from backend.app.brain.persona import build_system_prompt, extract_emotion_and_clean
from backend.app.brain.vision_scout import CALIBRATED_SCOUT_PROMPT, encode_image_data_url

MODEL = "qwen3.5:9b"
LOCAL = "http://127.0.0.1:11434"
SHORT = "你是小豆，中文自驾副驾旅伴。像朋友一样自然接话，口语短句，先回答问题，不用表情、标题或列表。"
STYLE = "遵守用户指定的长度和格式，只要答案时不加前后缀。一般只说一两句，抓住一个具体细节接话，不重复提问。对方倾诉时先共情，不急着给方案。以最近的纠正为准，不知道就直说，不虚构见闻或操作。"
PROFILES = {
    "base": (0.72, None, ""),
    "cool": (0.3, 0.85, ""),
    "warm": (0.65, 0.9, STYLE),
    "steady": (0.4, 0.85, STYLE),
}
CLOCK = time.perf_counter
FOCUS = (
    "\n只输出能直接念给对方听的答复。当前问题优先，日常闲聊不硬扯旅行、地名、车况。"
    "先判断对方想要什么：要结果就只给结果，不添加理由或语气词；要陪伴就接住对方提到的一个细节，"
    "一句话说到心里，不说教，不演戏；缺关键指代时只问一个澄清问题。不要虚构经历。"
    "数字和时间先在心里换算并核对。通常不超过35个汉字。"
    "风格示例：对方说‘我画了好久，他看了一眼就走了’，答‘花了那么多心思，却只换来一眼，真让人失落。’"
    "对方说‘只说第二样，梨和桃’，答‘桃’。对方说‘这合适吗’，没有上下文时答‘你说的是哪件事呀？’"
)
PROFILES.update(focus=(0.35, 0.8, FOCUS), soft=(0.55, 0.85, FOCUS))
PROFILES.update(compact=(0.35, 0.8, ""), natural=(0.55, 0.85, ""), daily=(0.55, 0.85, ""))


def messages(row, system):
    return [{"role": "system", "content": system}] + [
        {"role": ("user", "assistant")[i % 2], "content": part}
        for i, part in enumerate(row["dialogue"].split("|"))
    ]


async def chat(client, row, profile, system, seed):
    temp, top_p, style = PROFILES[profile]
    if profile in ("compact", "natural", "daily"):
        system = build_system_prompt(
            WorldStateBlackboard(),
            "",
            compact_chat=True,
            conversation_text="\n".join(row["dialogue"].split("|")[::2]) if profile == "daily" else "",
        )
    body = dict(
        model=MODEL,
        messages=messages(row, system + style),
        stream=True,
        reasoning_effort="none",
        temperature=temp,
        seed=seed,
        max_tokens=192,
    )
    if top_p:
        body["top_p"] = top_p
    if profile in ("focus", "soft", "compact", "natural", "daily"):
        body["presence_penalty"] = 0.1
    start = CLOCK()
    times = []
    clause = None
    raw = ""
    async with client.stream("POST", LOCAL + "/v1/chat/completions", json=body) as res:
        res.raise_for_status()
        async for line in res.aiter_lines():
            if not line.startswith("data:") or "[DONE]" in line:
                continue
            delta = json.loads(line[5:])["choices"][0]["delta"]
            if delta.get("reasoning_content") or delta.get("reasoning"):
                raise RuntimeError("unexpected reasoning")
            if not delta.get("content"):
                continue
            times.append(CLOCK() - start)
            raw += delta["content"]
            if clause is None and split_speech_buffer(extract_emotion_and_clean(raw)[1], True)[0]:
                clause = times[-1]
    end = CLOCK() - start
    return dict(
        answer=extract_emotion_and_clean(raw)[1],
        ttft=times[0],
        clause=clause or end,
        total=end,
        gap=max((b - a for a, b in zip(times, times[1:])), default=0),
    )


async def scout(client, img):
    body = dict(
        model=MODEL,
        stream=False,
        think=False,
        format="json",
        options=dict(temperature=0.15, num_predict=180, num_ctx=32768),
        messages=[
            dict(role="system", content="你是车载前挡视觉观察哨，请严格只输出一行合法JSON，不要输出多余解释。"),
            dict(role="user", content=CALIBRATED_SCOUT_PROMPT, images=[img]),
        ],
    )
    res = await client.post(LOCAL + "/api/chat", json=body)
    res.raise_for_status()
    return isinstance(json.loads(res.json()["message"]["content"]).get("should_speak"), bool)


async def main(args):
    with Path(__file__).with_suffix(".tsv").open(encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f, delimiter="\t") if r["split"] == args.split]
    live = args.mode in ("load", "periodic")
    system = (
        (build_system_prompt(WorldStateBlackboard(), "") + "\n首句尽量用六到十二个字直接回应，先说重点，再按需补充。不要复述历史里的打断标记。")
        if live or args.cockpit
        else SHORT
    )
    images = []
    if live:
        for path in sorted(args.photos.glob("*.jpg")):
            with Image.open(path) as img:
                images.append(encode_image_data_url(img).split(",")[1])
        if not images:
            raise ValueError("Pass --photos with jpg files")
    cloud = args.mode == "cloud"
    if cloud:
        from dotenv import dotenv_values

        cfg = dotenv_values(ROOT / ".env")
        if args.split not in ("test", "fresh") or args.repeat != 1 or len(rows) > 30:
            raise ValueError("Cloud mode is restricted to one synthetic evaluation pass")
    groups = ["cloud"] if cloud else ["idle", "overlap", "cancel"] if live else args.profiles
    async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
        if not cloud:
            await chat(client, rows[0], "base", system, 0)
        if live:
            await scout(client, images[0])
        if args.mode == "periodic":
            # Accelerated frame replay. Skip ticks while the user is speaking.
            start = CLOCK()
            active = None
            busy = False
            completed = skipped = cancelled = 0

            async def ticks():
                nonlocal active, completed, skipped, cancelled
                index = 0
                while True:
                    await asyncio.sleep(max(0, start + index * 3 - CLOCK()))
                    index += 1
                    if busy:
                        skipped += 1
                        continue
                    active = asyncio.create_task(scout(client, images[(index - 1) % len(images)]))
                    try:
                        completed += int(await active)
                    except asyncio.CancelledError:
                        if asyncio.current_task().cancelling():
                            raise
                        cancelled += 1

            ticker = asyncio.create_task(ticks())
            try:
                for n in range(args.repeat * len(rows)):
                    await asyncio.sleep(max(0, start + 0.25 + 2.35 * n - CLOCK()))
                    busy = True
                    overlap = active is not None and not active.done()
                    if overlap and args.preempt:
                        active.cancel()
                        await asyncio.gather(active, return_exceptions=True)
                    out = await chat(client, rows[n % len(rows)], args.profiles[0], system, 42 + n)
                    busy = False
                    print(
                        json.dumps(
                            dict(
                                n=n,
                                overlap=overlap,
                                completed=completed,
                                skipped=skipped,
                                cancelled=cancelled,
                                **out
                            ),
                            ensure_ascii=False,
                        ),
                        flush=True,
                    )
            finally:
                ticker.cancel()
                await asyncio.gather(ticker, return_exceptions=True)
                if not ticker.cancelled():
                    ticker.result()
            return
        for n in range(args.repeat * len(rows)):
            row = rows[n % len(rows)]
            for group in groups[n % len(groups) :] + groups[: n % len(groups)]:
                task = None
                if live and group != "idle":
                    task = asyncio.create_task(scout(client, images[n % len(images)]))
                    await asyncio.sleep([0.1, 0.3, 0.5][(n // 3 + n) % 3])
                    if task.done():
                        raise RuntimeError("scout already finished")
                    if group == "cancel":
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                if cloud:
                    res = await client.post(
                        cfg["LLM_CHAT_BASE_URL"].rstrip("/") + "/chat/completions",
                        headers={"Authorization": "Bearer " + cfg["LLM_CHAT_API_KEY"]},
                        json=dict(
                            model=cfg["LLM_CHAT_MODEL"],
                            messages=messages(row, SHORT + STYLE),
                            temperature=0.65,
                            top_p=0.9,
                            max_tokens=512,
                        ),
                    )
                    res.raise_for_status()
                    data = res.json()
                    out = dict(answer=data["choices"][0]["message"]["content"], model=data.get("model"))
                else:
                    out = await chat(client, row, args.profiles[0] if live else group, system, 42 + n)
                if task and group == "overlap":
                    out["scout_valid"] = await task
                a = out["answer"] or ""
                ok = bool(
                    re.search(row["want"], a)
                    and not re.search(row["avoid"], a)
                    and len(a) <= int(row["limit"])
                    and not re.search(r"[*#\x60]", a)
                )
                print(
                    json.dumps(dict(n=n, group=group, kind=row["kind"], ok=ok, **out), ensure_ascii=False),
                    flush=True,
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["quality", "cloud", "load", "periodic"])
    parser.add_argument("--preempt", action="store_true")
    parser.add_argument("--cockpit", action="store_true", help="Use the project persona locally")
    parser.add_argument("--split", choices=["dev", "test", "fresh", "daily"], default="dev")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--profiles", nargs="+", choices=PROFILES, default=list(PROFILES))
    parser.add_argument("--photos", type=Path)
    asyncio.run(main(parser.parse_args()))
