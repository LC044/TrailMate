"""One disposable, local-only dialogue preview. No HUD, tools or memory writes."""

import asyncio
from copy import deepcopy
import logging
import re
from contextlib import aclosing
from urllib.parse import urlsplit

from ..brain.dispatch import select_tools
from ..brain.fast_brain import should_mount_cockpit_tools

log = logging.getLogger("uvicorn.error")


def loopback(url):
    target = urlsplit(url or "")
    return target.scheme in ("http", "https") and target.hostname in ("127.0.0.1", "localhost", "::1")


def casual(text):
    return (
        4 <= len(text) <= 80
        and not select_tools(text)
        and not should_mount_cockpit_tools(text)
        and not re.search(
            r"提醒|闹钟|设置|切换|静音|安静|停下|别说|取消|导航|改道|目的地|途经|路线|"
            r"改去|改到|不对|算了|拍照|记录|手账|记住|忘掉|撤回|记得|刚才|时间轴|"
            r"危险|超车|刹车|救命|犯困|疲劳|[<>\[\]]|(?:然后|但是|因为|如果|还是|帮我|我想|那个|就是|去|到)[，。？！…]*$",
            text,
        )
        and bool(re.search(r"聊|陪我|诗|笑话|故事|喜欢|开心|难过|好想|好看|好美|有点|真美|漂亮|心情|我家|好玩|有趣|好听|好吃", text))
    )


class _Head:
    """Pause a producer after one item. Close its HTTP stream in the owning task."""

    def __init__(self, source, on_first=None):
        self.queue = asyncio.Queue(maxsize=1)
        self.resume = asyncio.Event()
        self.cancelled = False
        self.task = asyncio.create_task(self._pump(source, on_first))

    async def _pump(self, source, on_first):
        error = None
        try:
            async with aclosing(source):
                async for item in source:
                    if not self.resume.is_set():
                        if on_first:
                            on_first(item)
                        await self.queue.put(item)
                        await self.resume.wait()
                    else:
                        await self.queue.put(item)
        except Exception as exc:
            error = exc
        await self.queue.put(error)

    def cancel(self):
        if self.cancelled:
            return
        self.cancelled = True
        self.task.cancel()
        if not self.queue.empty():
            self.queue.get_nowait()
        self.queue.put_nowait(None)

    async def consume(self, fallback, before_first=None):
        first = True
        try:
            while True:
                item = await self.queue.get()
                if item is None or isinstance(item, Exception):
                    if first:
                        async with aclosing(fallback()) as normal:
                            async for value in normal:
                                yield value
                    elif item is not None:
                        raise item
                    return
                if first:
                    first = False
                    self.resume.set()
                    if before_first:
                        await before_first()
                yield item
        finally:
            self.cancel()


class ReplyDraft:
    def __init__(self, voice_id, trip, text, tts, discard=None):
        self.voice_id, self.trip, self.text = voice_id, trip, text
        self.tts = tts
        self.reply = self.audio = self.emotion = None
        self.used = self.closed = False

        def expire():
            self.close()
            if discard:
                discard(voice_id)

        self.expiry = asyncio.get_running_loop().call_later(2, expire)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.expiry.cancel()
        for head in (self.reply, self.audio):
            if head:
                head.cancel()

    @staticmethod
    def _key(request):
        return (
            request["base_url"], request["model"], request["provider_tag"],
            request.get("route"), request.get("api_key"), request["sys_prompt"],
            request["user_text"], deepcopy(request["working_context"]),
        )

    def prime(self, factory, request):
        if self.closed or request["enable_tools"] or request["image_data_url"] or not loopback(request["base_url"]):
            return

        async def capture(emotion, tag):
            self.emotion = (emotion, tag)

        self.key = self._key(request)
        self.reply = _Head(factory(**{**request, "on_emotion": capture}), self._synthesize)

    def stream(self, factory, request):
        def normal():
            return factory(**request)

        if (self.closed or self.used or not self.reply or request["enable_tools"]
                or request["image_data_url"] or self.key != self._key(request)):
            self.close()
            return normal()
        self.used = True
        self.expiry.cancel()

        async def confirmed():
            log.info("voice_speculation matched=llm")
            if self.emotion and request["on_emotion"]:
                await request["on_emotion"](*self.emotion)

        return self.reply.consume(normal, confirmed)

    def _voice(self, sentence):
        tts = self.tts
        preset = tts.voice_preset
        url = tts.custom_remote_tts_url or tts.local_cosyvoice_url
        if (preset == "moss" or tts.preferred_engine not in ("auto", "remote_cosyvoice")
                or not loopback(url) or tts._prefer_fast_voice(preset)):
            return None
        return url, preset, tts.lexicon.apply(sentence.strip())

    def _synthesize(self, sentence):
        if self.closed or self.used:
            return
        try:
            self.voice = self._voice(sentence)
        except Exception:
            log.debug("Voice preview unavailable", exc_info=True)
            return
        if self.voice:
            _, preset, spoken = self.voice
            self.sentence = sentence

            async def synthesize():
                async with aclosing(self.tts._stream_cosyvoice2_chunks(spoken, preset)) as chunks:
                    async for data, mime in chunks:
                        yield data, mime, "local_cosyvoice2_gpu"

            self.audio = _Head(synthesize())

    def packets(self, sentence, normal):
        if not (self.used and not self.closed and self.audio and self.sentence == sentence
                and self.voice == self._voice(sentence)):
            if self.audio:
                self.audio.cancel()
            return normal()

        async def confirmed():
            log.info("voice_speculation matched=tts")

        return self.audio.consume(normal, confirmed)
