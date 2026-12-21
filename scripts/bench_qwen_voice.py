"""Local SenseVoice -> FastBrain -> CosyVoice2 stress replay. No physical sensors."""
import argparse
import asyncio
import io
import json
import pathlib
import struct
import wave
from unittest.mock import Mock, AsyncMock

import httpx
import numpy as np
import sherpa_onnx
from PIL import Image

from bench_qwen_dialogue import (
    CLOCK,
    ROOT,
    MODEL,
    LOCAL,
    CALIBRATED_SCOUT_PROMPT,
    encode_image_data_url,
    WorldStateBlackboard,
)
from backend.app.brain.fast_brain import FastBrain
from backend.app.brain.llm_router import ResolvedLLMEndpoint
from backend.app.brain.vision_scout import ManeuverAndVisionScout

QUESTIONS = ["今天有点累，陪我说句话吧。", "我家猫在沙发上睡着了。", "外面风很大，写一句小诗吧。", "怎么形容一碗热汤面呢？", "同事夸我今天很有精神。", "好想去海边吹吹风啊。"]
TTS = "http://127.0.0.1:9880"


async def frames(client, text):
    buf = bytearray()
    async with client.stream(
        "POST", TTS + "/tts_stream", json={"text": text, "preset": "xiaoyi"}
    ) as response:
        response.raise_for_status()
        async for block in response.aiter_bytes():
            buf.extend(block)
            while len(buf) >= 5:
                last, size = struct.unpack(">BI", buf[:5])
                if len(buf) < 5 + size:
                    break
                with wave.open(io.BytesIO(buf[5 : 5 + size])) as wav:
                    assert wav.getnchannels() == 1 and wav.getsampwidth() == 2
                    yield np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2"), wav.getframerate()
                del buf[: 5 + size]
                if last:
                    return
    raise ValueError("Missing final WAV")


async def run(args, ws=None):
    folder = ROOT / "data/models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue"
    rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(folder / "model.int8.onnx"),
        tokens=str(folder / "tokens.txt"),
        num_threads=4,
        language="zh",
        use_itn=True,
    )

    def recognize(samples):
        stream = rec.create_stream()
        stream.accept_waveform(16000, samples)
        rec.decode_stream(stream)
        return stream.result.text.strip()

    images = []
    for path in sorted(args.photos.glob("*.jpg")):
        with Image.open(path) as image:
            images.append(encode_image_data_url(image).split(",")[1])
    assert images
    router = Mock()
    ep = ResolvedLLMEndpoint("chat", LOCAL + "/v1", "ollama", MODEL, "local", True, True, True, 16)
    router.resolve_cloud_endpoint.return_value = ep
    router.resolve_scout_endpoint.return_value = ep
    bb = WorldStateBlackboard()
    brain = FastBrain(None, None, None, llm_router=router)
    scout = ManeuverAndVisionScout(None, bb, None, router, None, AsyncMock(return_value=MODEL), AsyncMock())
    async with httpx.AsyncClient(trust_env=False, timeout=60) as client:
        status = (await client.get(TTS + "/health")).json()
        assert status["ready"]
        print(json.dumps(status), flush=True)
        (
            await client.post(LOCAL + "/api/generate", json=dict(model=MODEL, options=dict(num_ctx=32768)))
        ).raise_for_status()
        samples = []
        for q in QUESTIONS:
            chunks = [(pcm, rate) async for pcm, rate in frames(client, q)]
            audio = np.concatenate([pcm for pcm, _ in chunks]) / 32768.0
            samples.append(
                np.interp(
                    np.arange(0, len(audio), chunks[0][1] / 16000), np.arange(len(audio)), audio
                ).astype("float32")
            )

        async def answer(text):
            async for sentence, provider in brain.stream_reply(text, bb, [], {}):
                if "qwen3.5" not in provider:
                    raise RuntimeError(provider)
                yield sentence

        async def observe(i):
            return await scout.analyze_with_scout(
                "data:image/jpeg;base64," + images[i % len(images)], CALIBRATED_SCOUT_PROMPT
            )

        await observe(0)
        _ = [s async for s in answer(QUESTIONS[0])]
        begin = CLOCK()
        i = 0
        while i < args.rounds or CLOCK() - begin < args.seconds:
            k = i % len(samples)
            mode = ("idle", "overlap", "yield")[(i + i // len(samples)) % 3]
            task = None
            if mode != "idle":
                task = asyncio.create_task(observe(i // len(samples) + k))
                await asyncio.sleep(0.25)
            collision = bool(task and not task.done())
            start = CLOCK()
            if mode == "yield":
                scout.yield_to_dialogue()
            text = await asyncio.to_thread(recognize, samples[k])
            asr = CLOCK() - start
            q = asyncio.Queue()

            async def produce():
                try:
                    async for sentence in answer(text):
                        await q.put((sentence, CLOCK() - start))
                finally:
                    await q.put(None)

            first = clause = end = gap = duration = 0
            result = []
            probe = {}
            async with asyncio.TaskGroup() as group:
                group.create_task(produce())
                while (part := await q.get()) is not None:
                    sentence, ready = part
                    result.append(sentence)
                    clause = clause or ready
                    async for pcm, rate in frames(client, sentence):
                        t = CLOCK() - start
                        if not first and ws is not None:
                            data = io.BytesIO()
                            with wave.open(data, "wb") as stream:
                                stream.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                                stream.writeframes(pcm.tobytes())
                            await ws.send(data.getvalue())
                            probe = json.loads(await asyncio.wait_for(ws.recv(), 3))
                            probe["ack"] = CLOCK() - start
                        if first:
                            gap += max(0, t - end)
                        first = first or t
                        end = max(t, end) + len(pcm) / rate
                        duration += len(pcm) / rate
            done = CLOCK() - start
            visual = await task if task else {}
            if not first or not text:
                raise ValueError("Empty ASR or TTS")
            print(
                json.dumps(
                    dict(
                        probe=probe,
                        i=i,
                        mode=mode,
                        elapsed=CLOCK() - begin,
                        question=QUESTIONS[k],
                        text=text,
                        reply="".join(result),
                        collision=collision,
                        preempted=visual.get("_preempted", False),
                        valid=isinstance(visual.get("should_speak"), bool),
                        asr=asr,
                        clause=clause,
                        first=first,
                        done=done,
                        gap=gap,
                        duration=duration,
                    ),
                    ensure_ascii=False,
                ),
                flush=True,
            )
            i += 1
        await brain._local_http.aclose()


async def browser_run(args):
    from websockets.asyncio.server import serve
    from secrets import token_hex

    path = "/" + token_hex(16)
    ready = asyncio.get_running_loop().create_future()

    async def connect(ws):
        if ws.request.path == path and not ready.done():
            ready.set_result(ws)
            await ws.wait_closed()

    def index(connection, request):
        if request.headers.get("Upgrade") is None:
            response = connection.respond(200, "<title>Audio probe</title>")
            del response.headers["Content-Type"]
            response.headers["Content-Type"] = "text/html"
            return response

    async with serve(connect, "127.0.0.1", 0, process_request=index) as server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}{path}"
        proc = await asyncio.create_subprocess_exec(
            args.browser_python, str(pathlib.Path(__file__).with_name("qwen_audio_probe.py")), url
        )
        try:
            ws = await asyncio.wait_for(ready, 20)
            await run(args, ws)
        finally:
            server.close()
            try:
                await asyncio.wait_for(proc.wait(), 8)
            except asyncio.TimeoutError:
                proc.terminate()
                await proc.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--photos", type=pathlib.Path, required=True)
    parser.add_argument("--rounds", type=int, default=36)
    parser.add_argument("--seconds", type=int, default=0)
    parser.add_argument("--browser-python", help="Python interpreter with Playwright and headless Chromium")
    args = parser.parse_args()
    asyncio.run(browser_run(args) if args.browser_python else run(args))
