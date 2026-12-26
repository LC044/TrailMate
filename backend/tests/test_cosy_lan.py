import struct

import httpx
import pytest
from app.tts.tts_router import TTSRouter

WAV = b"RIFF" + bytes(4) + b"WAVE" + bytes(512)
URL = "http://192.168.1.20:9880/tts"


def frame(last):
    return struct.pack(">BI", last, len(WAV)) + WAV


class Fragments(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield frame(0)[:2]
        yield frame(0)[2:] + frame(1)[:20]
        yield frame(1)[20:]


@pytest.mark.parametrize("path", ["/tts", "/tts_stream", "/tts/"])
async def test_remote_chunks(monkeypatch, path):
    monkeypatch.setattr(TTSRouter, "_init_sherpa_tts", lambda self: None)
    tts = TTSRouter(custom_remote_tts_url=URL[:-4] + path + "?voice=1")
    tts.preferred_engine = "remote_cosyvoice"

    def handler(req):
        assert str(req.url) == URL + "_stream?voice=1"
        return httpx.Response(200, stream=Fragments())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        monkeypatch.setattr(tts, "_get_local_cosy_client", lambda: c)
        packets = [item async for item in tts.synthesize_sentence_stream("测试语音")]
    assert [item[:2] for item in packets] == [
        (WAV, "audio/wav;part=1"),
        (WAV, "audio/wav"),
    ]
    assert tts.cosyvoice_ready


@pytest.mark.parametrize("status", [404, 405, 503, 200])
async def test_legacy_or_interrupted(monkeypatch, status):
    monkeypatch.setattr(TTSRouter, "_init_sherpa_tts", lambda self: None)
    tts = TTSRouter(custom_remote_tts_url=URL)
    paths = []

    def handler(req):
        paths.append(req.url.path)
        if req.url.path == "/tts":
            return httpx.Response(
                200, content=WAV, headers={"content-type": "audio/wav"}
            )
        return httpx.Response(status, content=frame(0) + frame(1)[:2])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        monkeypatch.setattr(tts, "_get_local_cosy_client", lambda: c)
        packets = [
            item async for item in tts._stream_cosyvoice2_chunks("测试", "xiaoyi")
        ]
    if status in (404, 405):
        assert paths == ["/tts_stream", "/tts"]
        assert packets == [(WAV, "audio/wav")]
    else:
        assert paths == ["/tts_stream"]
        assert packets == ([(WAV, "audio/wav;part=1")] if status == 200 else [])
        assert not tts.cosyvoice_ready
