"""Run with the CosyVoice Python environment. No weights or GPU required."""
import threading
import unittest
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

import torch

from cosy_decode import fast_sampler, stream_cached_voice
from cosyvoice_server import CosyVoice2Runtime


class StreamTest(unittest.TestCase):
    def test_fast_sampler_preserves_seed_order_and_repeat_penalty(self):
        from cosyvoice.utils.common import ras_sampling

        self.assertIs(fast_sampler(ras_sampling), ras_sampling)
        for k in (20, 25):
            original = partial(ras_sampling, top_p=0.8, top_k=k, win_size=10, tau_r=0.1)
            fast = fast_sampler(original)
            self.assertIsNot(fast, original)
            for seed in range(16):
                torch.manual_seed(seed)
                for scores in (torch.randn(6564), torch.zeros(64), torch.randn(64).round(),
                               torch.tensor([15.0] + [0.0] * 63)):
                    history = [0, 1, 2]
                    torch.manual_seed(seed)
                    reference = scores.clone()
                    expected = original(reference, history, 25)
                    torch.manual_seed(seed)
                    actual = scores.clone()
                    self.assertEqual(fast(actual, history, 25), expected)
                    self.assertTrue(torch.equal(actual, reference))

    def setUp(self):
        self.calls = []
        self.count = 100
        data = {
            name: torch.zeros(1, 12) for name in (
                "text", "text_len", "prompt_text", "prompt_text_len", "llm_prompt_speech_token",
                "llm_prompt_speech_token_len", "flow_prompt_speech_token", "prompt_speech_feat",
                "llm_embedding", "flow_embedding",
            )
        }

        def render(**kw):
            self.calls.append((kw["token_offset"], kw["token"].shape[1], kw["finalize"]))
            return kw["token"]

        self.model = SimpleNamespace(
            device="cpu", fp16=False, token_hop_len=25, token_max_hop_len=100, stream_scale_factor=2,
            flow=SimpleNamespace(pre_lookahead_len=3), hift_cache_dict={}, token2wav=render, silent_tokens=[],
            llm=SimpleNamespace(inference=lambda **kwargs: iter(range(self.count))),
        )
        self.engine = SimpleNamespace(
            frontend=SimpleNamespace(frontend_zero_shot=lambda *args: data), model=self.model, sample_rate=24000,
        )

    def test_prompt_padding_lookahead_and_final_block(self):
        list(stream_cached_voice(self.engine, "测试", "xiaoyi"))
        self.assertEqual(self.calls, [(0, 41, False), (38, 91, False), (88, 100, True)])
        self.assertEqual(self.model.token_hop_len, 25)
        self.assertFalse(self.model.hift_cache_dict)

    def test_v3_limits_consecutive_silence_and_resets_after_speech(self):
        self.model.silent_tokens = [1, 2]
        self.model.llm.inference = lambda **kwargs: iter([1, 2] * 4 + [9] + [1] * 6)
        blocks = list(stream_cached_voice(self.engine, "好", "xiaoyi"))
        self.assertEqual(blocks[0]["tts_speech"].tolist(), [[1, 2, 1, 2, 1, 9] + [1] * 5])
        self.assertFalse(self.model.hift_cache_dict)

    def test_short_text_flushes_once(self):
        self.count = 12
        list(stream_cached_voice(self.engine, "好", "xiaoyi"))
        self.assertEqual(self.calls, [(0, 12, True)])

    def test_long_input_has_one_final_ack(self):
        runtime = CosyVoice2Runtime.__new__(CosyVoice2Runtime)
        runtime.engine = self.engine
        runtime.device = "cuda"
        runtime.priority_stream = True
        runtime._stream_native = lambda text, preset: iter([(text, True)])
        text = "路边的白杨树在秋天变成金色，阳光落在水面上，" * 5 + "远处是雪山。"
        packets = list(runtime.iter_wav_chunks_tagged(text))
        self.assertGreater(len(packets), 1)
        self.assertEqual("".join(p[0] for p in packets), text)
        self.assertEqual([p[1] for p in packets], [False] * (len(packets) - 1) + [True])

    def test_interrupt_releases_cache_without_tail(self):
        cancelled = threading.Event()
        stream = stream_cached_voice(self.engine, "测试", "xiaoyi", cancelled)
        next(stream)
        cancelled.set()
        self.assertEqual(list(stream), [])
        self.assertFalse(self.model.hift_cache_dict)

    def test_fallback_never_repeats_a_started_sentence(self):
        for started in (False, True):
            runtime = CosyVoice2Runtime.__new__(CosyVoice2Runtime)
            runtime._lock = threading.Lock()
            runtime.engine = self.engine
            runtime.priority_stream = True
            runtime.flow_graphs = {1: None, 2: None}
            packet = {"tts_speech": torch.ones(10)}
            self.engine.inference_zero_shot = lambda *a, **kw: iter([packet])

            def fail(*args):
                if started:
                    yield packet
                raise RuntimeError("simulated decoder failure")

            out = []
            spec = {"mode": "zero_shot", "spk_cache_id": "tc_xiaoyi", "prompt_text": "你好"}
            with patch("cosy_decode.stream_cached_voice", fail):
                if started:
                    with self.assertRaises(RuntimeError):
                        runtime._synthesize_single_f32("测试", spec, "xiaoyi", 1, out.append)
                else:
                    runtime._synthesize_single_f32("测试", spec, "xiaoyi", 1, out.append)
            self.assertEqual(len(out), 1)
            self.assertFalse(runtime.priority_stream)


if __name__ == "__main__":
    unittest.main()
