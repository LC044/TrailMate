"""Offline fixtures and optional configured remote tests. Never invoke real cockpit actions."""

import asyncio
import base64
import json
import sqlite3
import sys
import time
import wave
from types import SimpleNamespace as NS
from unittest.mock import Mock

import bench_qwen_voice as v
import httpx
import numpy as np

from backend.app.agent.supervisor import Supervisor
from backend.app.brain.cockpit_tools import COCKPIT_TOOLS_SCHEMA as tools
from backend.app.brain.fast_brain import should_mount_cockpit_tools

out = v.ROOT / "output/duplex"
out.mkdir(exist_ok=True, parents=True)
v.TTS = "http://127.0.0.1:19880"
now = time.perf_counter
questions = [
    "今天有点累，陪我说句话吧。",
    "我家猫在沙发上睡着了。",
    "外面风很大，写一句小诗吧。",
    "好想去海边吹吹风啊。",
    "二十分钟后提醒我喝水。",
    "别提醒我喝水了，我没让你设提醒。",
    "前方三十公里内有充电站吗？",
    "安静十五分钟。",
    "今天上午十点半我们聊了什么？",
    "把目的地改成成都，不对，改去重庆，先经过遂宁。",
    "本来想改道去成都，算了，还是按原路线走。",
    "下午四点半提醒我找酒店。",
    "给我讲一个长一点的童话故事。",
    "停一下，二十分钟后提醒我喝水。",
]
prompt = "你是中文自驾旅伴。简短口语回应。使用工具办理明确指令，以最后一次更正为准。取消、闲聊、否定均不调用工具。未收到结果不能称已执行。模拟路线为绵阳到南充。"


def save(name, row):
    with (out / (name + ".jsonl")).open("a", encoding="utf8") as f:
        print(json.dumps(row, ensure_ascii=False), file=f)
    print(row, flush=True)


def recognizer():
    d = v.ROOT / "data/models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue"
    rec = v.sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(d / "model.int8.onnx"),
        tokens=str(d / "tokens.txt"),
        language="zh",
        num_threads=4,
        use_itn=True,
    )

    def decode(pcm, rate=16000):
        s = rec.create_stream()
        s.accept_waveform(rate, pcm.astype("float32") / 32768)
        rec.decode_stream(s)
        return s.result.text.strip()

    return decode


async def fixtures(c):
    decode = recognizer()
    for i, q in enumerate(questions):
        p = out / f"q{i}.npy"
        if not p.exists():
            b = [(x, r) async for x, r in v.frames(c, q)]
            a = np.concatenate([x for x, r in b])
            a = np.interp(
                np.arange(0, len(a), b[0][1] / 16000), np.arange(len(a)), a
            ).astype("<i2")
            idx = np.flatnonzero(abs(a.astype(float)) > 300)
            np.save(p, a[: idx[-1] + 1])
        a = np.load(p)
        t = now()
        save("inputs", {"i": i, "text": decode(a), "ms": round(1000 * (now() - t))})


def route(conn, online):
    router = Mock()
    router.resolve_cloud_endpoint.return_value = NS(**conn)
    router.resolve_local_endpoint.return_value = NS(
        base_url=v.LOCAL + "/v1", default_model=v.MODEL, api_key="ollama"
    )
    host = NS(llm_router=router, fast_brain=NS(network_tier="L1" if online else "L3"))
    return Supervisor.endpoint(
        NS(host=host, settings=NS(slow_agent_allow_cloud=True)),
        {"source": "user", "input": '{"allow_cloud":true}'},
    )


async def evaluate(c, online):
    inputs = {
        x["i"]: x["text"]
        for x in map(json.loads, (out / "inputs.jsonl").read_text("utf8").splitlines())
    }
    pool = json.loads((v.ROOT / "data/trips/llm_routing.json").read_text("utf-8-sig"))[
        "connections"
    ]
    cfg = next(x for x in pool if x["default_model"].lower().startswith("deepseek"))
    ep, remote = route(cfg, online)
    assert online == remote
    for i in [1, 4, 5, 6, 7, 8, 9, 10, 11, 13]:
        data = {
            "model": ep.default_model,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": inputs[i]},
            ],
            "tools": tools,
            "temperature": 0.1,
            "max_tokens": 512,
        }
        if online:
            data["thinking"] = {"type": "disabled"}
        else:
            data["think"] = False
        t = now()
        try:
            resp = await c.post(
                ep.base_url.rstrip("/") + "/chat/completions",
                json=data,
                headers={"Authorization": "Bearer " + ep.api_key},
            )
            if resp.status_code != 200:
                print(resp.status_code)
                break
            j = resp.json()
            msg = j["choices"][0]["message"]
            calls = [x["function"] for x in msg.get("tool_calls") or []]
            save(
                "cloud" if online else "local",
                {
                    "i": i,
                    "model": ep.default_model,
                    "ms": round((now() - t) * 1000),
                    "calls": calls,
                    "answer": (msg.get("content") or "")[:90],
                },
            )
        except (httpx.HTTPError, ValueError, KeyError) as e:
            print(i, type(e).__name__, flush=True)


async def hybrid(c):
    """Simulate an asynchronous proposal and commit on synthetic data only."""
    decode = recognizer()
    pool = json.loads((v.ROOT / "data/trips/llm_routing.json").read_text("utf-8-sig"))[
        "connections"
    ]
    ep, remote = route(
        next(x for x in pool if x["default_model"].lower().startswith("deepseek")), True
    )
    assert remote
    db = sqlite3.connect(":memory:")
    db.execute(
        "create table reminders(turn integer primary key, minutes int, message text)"
    )
    db.execute("create table places(category text, km integer, name text)")
    db.execute("insert into places values('ev_charger',18,'测试东站')")
    for i in [4, 5, 6, 7, 8, 9, 10, 11, 13]:
        a = np.load(out / f"q{i}.npy")
        t = now()
        text = decode(a)
        gated = should_mount_cockpit_tools(text)
        row = {"i": i, "gate": gated, "asr": round(1000 * (now() - t))}
        if not gated:
            save("hybrid", row)
            continue
        data = {
            "model": ep.default_model,
            "messages": [
                {
                    "role": "system",
                    "content": prompt
                    + "途中改道仅修改前方未经过的站点，禁止重建全程。",
                },
                {"role": "user", "content": text},
            ],
            "tools": tools,
            "temperature": 0.1,
            "max_tokens": 512,
            "thinking": {"type": "disabled"},
        }

        async def propose(data=data):
            r = await c.post(
                ep.base_url.rstrip("/") + "/chat/completions",
                json=data,
                headers={"Authorization": "Bearer " + ep.api_key},
            )
            if r.status_code != 200:
                return []
            return [
                x["function"]
                for x in r.json()["choices"][0]["message"].get("tool_calls") or []
            ]

        job = asyncio.create_task(propose())
        ticks = []
        while not job.done():
            ticks.append(now())
            await asyncio.sleep(0.02)
        calls = await job
        row.update(ms=round(1000 * (now() - t)), calls=calls, ticks=len(ticks))
        line = ""
        if len(calls) == 1:
            name = calls[0]["name"]
            args = json.loads(calls[0]["arguments"])
            if (
                i in (4, 13)
                and name == "create_custom_trigger"
                and args.get("trigger_kind") == "delay_minutes"
                and args.get("delay_minutes") == 20
                and "喝水" in args.get("remind_message", "")
            ):
                for _ in range(2):
                    db.execute(
                        "insert or ignore into reminders values (?,?,?)",
                        (i, args["delay_minutes"], args["remind_message"]),
                    )
                row["writes"] = db.execute(
                    "select count(*) from reminders where turn=?", (i,)
                ).fetchone()[0]
                line = "二十分钟后提醒你喝水。"
            if i == 6 and name == "search_ahead_places" and args.get("max_km") == 30:
                place = db.execute(
                    "select name,km from places where category=? and km<=?",
                    (args.get("category"), args["max_km"]),
                ).fetchone()
                if place:
                    line = f"前方{place[1]}公里有{place[0]}充电站。"
        if line:
            row["reply"] = line
            async for x, _rate in v.frames(c, line):
                if "spoken" not in row and abs(x.astype(float)).max() > 300:
                    row["spoken"] = round(1000 * (now() - t))
        save("hybrid", row)
    db.close()


async def main():
    async with httpx.AsyncClient(trust_env=False, timeout=40) as c:
        for task in sys.argv[1:]:
            if task == "fixtures":
                await fixtures(c)
            elif task == "hybrid":
                await hybrid(c)
            elif task in ("cloud", "local"):
                await evaluate(c, task == "cloud")
            else:
                await replay(c, task)


async def baseline(c):
    decode = recognizer()
    router = Mock()
    router.resolve_cloud_endpoint.return_value = v.ResolvedLLMEndpoint(
        "chat", v.LOCAL + "/v1", "ollama", v.MODEL, "local", True, True, True, 30
    )
    brain = v.FastBrain(None, None, None, llm_router=router)
    bb = v.WorldStateBlackboard()
    for i in [3, 0, 1, 2, 3, 0, 1, 2, 3]:
        pcm = np.load(out / f"q{i}.npy")
        t = now()
        text = decode(pcm)
        async for sentence, provider in brain.stream_reply(text, bb, [], {}):
            llm = round(1000 * (now() - t))
            first = None
            async for x, rate in v.frames(c, sentence):
                if first is None and abs(x.astype(float)).max() > 300:
                    first = round(1000 * (now() - t))
            save(
                "baseline",
                {
                    "i": i,
                    "first": first,
                    "llm": llm,
                    "text": sentence,
                    "provider": provider,
                },
            )
            break


async def delegate(c, decode, a, row):
    text = await asyncio.to_thread(decode, a)
    pool = json.loads((v.ROOT / "data/trips/llm_routing.json").read_text("utf-8-sig"))[
        "connections"
    ]
    ep, remote = route(
        next(x for x in pool if x["default_model"].lower().startswith("deepseek")), True
    )
    assert remote
    data = {
        "model": ep.default_model,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": text},
        ],
        "tools": tools,
        "temperature": 0.1,
        "max_tokens": 512,
        "thinking": {"type": "disabled"},
    }
    response = await c.post(
        ep.base_url.rstrip("/") + "/chat/completions",
        json=data,
        headers={"Authorization": "Bearer " + ep.api_key},
    )
    if response.status_code != 200:
        return "服务不可用"
    calls = response.json()["choices"][0]["message"].get("tool_calls") or []
    if len(calls) == 1:
        call = calls[0]["function"]
        row["remote"] = call
        args = json.loads(call["arguments"])
        if (
            row["i"] == 6
            and call["name"] == "search_ahead_places"
            and args.get("category") == "ev_charger"
            and args.get("max_km") == 30
        ):
            return "模拟查询结果，前方18公里有测试东站充电站。"
        if (
            row["i"] == 4
            and call["name"] == "create_custom_trigger"
            and args.get("delay_minutes") == 20
        ):
            return "模拟设置失败，没有创建喝水提醒，请告知用户。"
        if row["i"] == 8 and call["name"] == "recall_timeline_moment":
            return "模拟记录，10点半聊了日落。"
    return "未执行任何操作。"


async def edge(i, mode, c, decode):
    import websockets

    async with websockets.connect("ws://127.0.0.1:18611/v1/realtime", proxy=None) as ws:

        async def send(**event):
            await ws.send(json.dumps(event, ensure_ascii=False))

        ready = json.loads(await ws.recv())
        rate = ready["session"]["audio"]["output"]["format"]["rate"]
        schema = [dict(type="function", **x["function"]) for x in tools]
        session = {
            "type": "realtime",
            "audio": {"input": {"format": {"type": "audio/pcm", "rate": 16000}}},
            "instructions": prompt,
        }
        if mode in ("native", "forced_tools", "forced480_tools"):
            session["tools"] = schema
        if mode == "default":
            session.pop("instructions")
        if mode == "delegate":
            session["instructions"] = (
                "你是中文旅伴，任何操作、提醒和查询都先调用delegate_task，结果回来后只能按结果简短回答，绝不能假称成功。"
            )
            session["tools"] = [
                {
                    "type": "function",
                    "name": "delegate_task",
                    "description": "交给后台处理当前请求，包括查询地点、回忆、提醒等。后台已有完整语音。",
                    "parameters": {"type": "object", "properties": {}},
                }
            ]
        await send(type="session.update", session=session)
        ack = json.loads(await ws.recv())
        if ack["type"] != "session.updated":
            raise ValueError(str(ack)[:250])
        a = np.load(out / f"q{i}.npy")
        t = now()
        end = t + len(a) / 16000
        start2 = None

        async def mic():
            k = 0
            data = a
            requested = False
            while True:
                if start2 and now() >= start2 and data is a:
                    data = np.load(out / "q13.npy")
                    k = 0
                frame = data[k : k + 320].tobytes().ljust(640, b"\0")
                await send(
                    type="input_audio_buffer.append",
                    audio=base64.b64encode(frame).decode(),
                )
                k += 320
                gap = 7680 if mode.startswith("forced480") else 1600
                if mode.startswith("forced") and not requested and k >= len(a) + gap:
                    requested = True
                    await send(type="response.create")
                await asyncio.sleep((t if data is a else start2) + k / 16000 - now())

        sender = asyncio.create_task(mic())
        row = {"i": i, "mode": mode, "calls": [], "text": "", "first": None}
        audio = bytearray()
        delegated = set()
        try:
            while now() < end + 24:
                e = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
                typ = e["type"]
                elapsed = round(1000 * (now() - end))
                if typ == "edgeinstant.decision" and not e.get("playback"):
                    row["decision"] = [e.get("action"), elapsed]
                if typ == "response.created":
                    row["created"] = elapsed
                if typ == "response.output_audio.delta":
                    block = base64.b64decode(e["delta"])
                    audio.extend(block)
                    if (
                        row["first"] is None
                        and len(block)
                        and abs(np.frombuffer(block, "<i2").astype(float)).max() > 300
                    ):
                        row["first"] = elapsed
                        if i == 12:
                            start2 = now() + 0.8
                elif typ == "response.output_audio_transcript.delta":
                    row["text"] += e["delta"]
                elif typ == "response.function_call_arguments.done":
                    row["calls"].append([e["name"], e["arguments"], elapsed])
                    if (
                        mode == "delegate"
                        and not delegated
                        and e["name"] == "delegate_task"
                    ):
                        delegated.add(e["turn"])
                        result = await delegate(c, decode, a, row)
                        row["result"] = result
                        row["return_ms"] = round(1000 * (now() - end))
                        await send(
                            type="conversation.item.create",
                            item={
                                "type": "function_call_output",
                                "call_id": e["call_id"],
                                "output": result,
                            },
                        )
                elif typ == "edgeinstant.playback.stop_requested" and start2:
                    row["stop"] = round(1000 * (now() - start2))
                    await send(type="response.cancel")
                elif typ == "response.done":
                    if e.get("turn") in delegated:
                        continue
                    row["status"] = e["response"]["status"]
                    if row["status"] != "completed":
                        row["details"] = e["response"].get("status_details")
                    if i != 12 or row["calls"] or row["status"] == "completed":
                        break
                elif typ == "error":
                    row["error"] = str(e)[:200]
                    break
        except TimeoutError:
            row["error"] = "timeout"
        finally:
            sender.cancel()
            row["seconds"] = round(len(audio) / 2 / rate, 2)
            with wave.open(str(out / f"{mode}{i}.wav"), "wb") as f:
                f.setparams((1, 2, rate, 0, "NONE", ""))
                f.writeframes(audio)
            save(mode, row)


async def replay(c, task):
    if task == "baseline":
        return await baseline(c)
    cases = {
        "plain": [3, 0, 1, 2, 3, 0, 1, 2, 3],
        "native": [1, 4, 5, 6, 7, 8, 9, 10, 11, 13, 12],
        "forced": [1, 3, 0, 2],
        "forced480": [1, 3, 0, 2],
        "forced_tools": [4, 6, 7, 9],
        "forced480_tools": [4, 6, 7, 8, 9, 10, 11, 13],
        "default": [1, 3],
        "delegate": [4, 6, 8],
    }
    decode = recognizer() if task == "delegate" else None
    for i in cases[task]:
        await edge(i, task, c, decode)
        await asyncio.sleep(0.3)


if __name__ == "__main__":
    asyncio.run(main())
