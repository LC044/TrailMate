"""Single-request CUDA graphs for CosyVoice speech decoding and streaming flow."""

from functools import partial
from inspect import getmodule
from uuid import uuid4

import numpy as np
import torch


def fast_sampler(sampler):
    """Keep CosyVoice RAS and its RNG draws, but avoid per-candidate tensor operations."""
    from cosyvoice.utils.common import ras_sampling

    if not isinstance(sampler, partial) or sampler.func is not ras_sampling or sampler.args:
        return sampler
    options = sampler.keywords
    k = options.get("top_k", 25)
    p = options.get("top_p", 0.8)
    window = options.get("win_size", 10)
    limit = window * options.get("tau_r", 0.1)

    def sample(scores, history, sampling):
        if scores.device.type != "cpu" or scores.dtype != torch.float32 or not 0 < k < scores.numel():
            return sampler(scores, history, sampling)
        probabilities = scores.softmax(dim=0)
        values, ids = probabilities.topk(k + 1)
        # topk does not guarantee original vocabulary order on ties.
        if values[k] == values[k - 1]:
            values, ids = probabilities.sort(descending=True, stable=True)
        elif (values[: k - 1] == values[1:k]).any():
            ids = ids[:k].sort().values
            values, order = probabilities[ids].sort(descending=True, stable=True)
            ids = ids[order]
        # Match upstream's sequential FP32 prefix sum, including the crossing token.
        prefix = np.cumsum(values[:k].numpy())
        count = min(k, int(prefix.searchsorted(np.float32(p))) + 1)
        idx = ids[values[:count].multinomial(1, replacement=True)].item()
        if history[-window:].count(idx) >= limit:
            scores[idx] = -float("inf")
            idx = scores.softmax(dim=0).multinomial(1, replacement=True).item()
        return idx

    return sample


@torch.inference_mode()
def accelerate_stream_start(decoder, warmup):
    """Capture up to two streaming shapes. Synthesis holds the model lock."""
    from cosyvoice.utils.mask import subsequent_chunk_mask

    # V2's convolutional decoder and V3's DiT each import their own mask function.
    flow_module = getmodule(type(decoder.estimator))
    upstream_mask = flow_module.add_optional_chunk_mask

    def static_mask(x, mask, dynamic, dynamic_left, decoding, chunk, left):
        # Keep the all-masked-row correction on the GPU, including the variable
        # final block. Calling .item() per layer stalls concurrent LLM decoding.
        if dynamic or dynamic_left or decoding or left != -1:
            return upstream_mask(x, mask, dynamic, dynamic_left, decoding, chunk, left)
        if chunk > 0:
            mask = mask & subsequent_chunk_mask(x.size(1), chunk, left, x.device)
        return mask | ~mask.any(dim=-1, keepdim=True)

    native = decoder.forward_estimator
    samples = {}

    def observe(*args):
        if len(samples) < 2 and len(args) == 7 and args[-1] is True:
            shape = tuple(args[0].shape)
            if shape not in samples:
                samples[shape] = [x.clone() for x in args[:-1]]
        return native(*args)

    decoder.forward_estimator = observe
    try:
        warmup()
    finally:
        decoder.forward_estimator = native

    def native_flow(*args):
        # Only the serialized synthesis worker enters the flow estimator.
        flow_module.add_optional_chunk_mask = static_mask
        try:
            return native(*args)
        finally:
            flow_module.add_optional_chunk_mask = upstream_mask

    def capture(inputs):
        # Capture only after the speech decoder thread has finished. Never record
        # concurrent CUDA work or reuse pointers owned by a previous utterance.
        torch.cuda.synchronize()
        stream = torch.cuda.Stream()
        with torch.cuda.stream(stream), torch.cuda.amp.autocast(cache_enabled=False):
            expected = native(*inputs, True)
            graph = torch.cuda.CUDAGraph()
            native_flow(*inputs, True)
            with torch.cuda.graph(graph, stream=stream):
                output = native_flow(*inputs, True)
            graph.replay()
            torch.testing.assert_close(output, expected, atol=0.01, rtol=0.001)
        stream.synchronize()
        return inputs, graph, output

    graphs = {}
    for shape, inputs in samples.items():
        try:
            graphs[shape] = capture(inputs)
        except (RuntimeError, ValueError, AssertionError) as exc:
            print(f"[CosyVoice2] Native flow for {shape}: {exc!r}")

    def estimate(*args):
        if len(args) != 7 or not graphs:
            return native(*args)
        shape = tuple(args[0].shape)
        if args[-1] is not True or shape not in graphs:
            return native_flow(*args)
        inputs, graph, output = graphs[shape]
        if any(x.shape != y.shape or x.dtype != y.dtype or x.device != y.device
               for x, y in zip(inputs, args)):
            return native(*args)
        try:
            for dst, src in zip(inputs, args):
                dst.copy_(src)
            graph.replay()
            return output.clone()
        except RuntimeError as exc:
            graphs.pop(shape, None)
            print(f"[CosyVoice2] Flow replay disabled for {shape}: {exc!r}")
            return native(*args)

    if graphs:
        decoder.forward_estimator = estimate
    return graphs


def stream_cached_voice(engine, text, speaker_id, cancelled=None):
    """Convert each complete CosyVoice block immediately, without polling."""
    model = engine.model
    data = engine.frontend.frontend_zero_shot(text, "", "", engine.sample_rate, speaker_id)
    prompt = data["flow_prompt_speech_token"]
    hop = model.token_hop_len
    # Keep the trained chunk boundaries, including the speaker prompt padding.
    boundary = hop + (-prompt.shape[1]) % hop
    lookahead = model.flow.pre_lookahead_len
    session = uuid4().hex
    offset = 0
    tokens = []

    def render(final):
        audio = model.token2wav(
            token=torch.tensor([tokens], dtype=torch.long, device=model.device),
            prompt_token=prompt, prompt_feat=data["prompt_speech_feat"],
            embedding=data["flow_embedding"], token_offset=offset, uuid=session,
            stream=not final, finalize=final,
        )
        return {"tts_speech": audio.cpu()}

    def generate():
        with torch.cuda.amp.autocast(enabled=model.fp16):
            yield from model.llm.inference(
                text=data["text"], text_len=data["text_len"].clone(),
                prompt_text=data["prompt_text"], prompt_text_len=data["prompt_text_len"],
                prompt_speech_token=data["llm_prompt_speech_token"],
                prompt_speech_token_len=data["llm_prompt_speech_token_len"],
                embedding=data["llm_embedding"], uuid=session,
            )

    model.hift_cache_dict[session] = None
    speech = generate()
    try:
        silence = 0
        for token in speech:
            if cancelled is not None and cancelled.is_set():
                return
            # CosyVoice3 llm_job suppresses silence after five consecutive FSQ tokens.
            silence = silence + 1 if token in model.silent_tokens else 0
            if silence > 5:
                continue
            tokens.append(token)
            if len(tokens) == boundary + lookahead:
                # Match the native vocoder precision outside the language model.
                with torch.cuda.amp.autocast(enabled=False):
                    block = render(False)
                yield block
                offset = boundary
                hop = min(model.token_max_hop_len, hop * model.stream_scale_factor)
                boundary += hop
        if cancelled is None or not cancelled.is_set():
            yield render(True)
    finally:
        speech.close()
        model.hift_cache_dict.pop(session, None)


@torch.inference_mode()
def install_fast_decode(lm):
    from transformers import StaticCache

    # CosyVoice2Runtime serializes synthesis, so one reusable KV cache is sufficient.
    native = lm.inference_wrapper
    backbone = lm.llm.model.model
    weight = lm.speech_embedding.weight
    capacity = 2048
    device = weight.device
    cache = StaticCache(config=backbone.config, max_batch_size=1, max_cache_len=capacity,
                        device=device, dtype=torch.float16)
    token = weight.new_zeros((1, 1, weight.size(1)))
    position = torch.zeros(1, device=device, dtype=torch.long)
    positions = torch.arange(capacity, device=device)

    def scores(x, pos):
        # Only speech logits are consumed. Skip the text vocabulary projection.
        hidden = backbone(inputs_embeds=x, past_key_values=cache, cache_position=pos,
                          use_cache=True, return_dict=True).last_hidden_state
        return lm.llm_decoder(hidden[:, -1]).log_softmax(dim=-1)[0]

    # Keep linear weights resident in the same precision used by autocast.
    for layer in backbone.modules():
        if isinstance(layer, torch.nn.Linear):
            layer.half()
    stream = torch.cuda.Stream()
    stream.wait_stream(torch.cuda.current_stream())
    # Cached casts may be freed on leaving autocast, invalidating captured pointers.
    with torch.cuda.stream(stream), torch.cuda.amp.autocast(cache_enabled=False):
        for _ in range(3):
            scores(token, position)
        graph = torch.cuda.CUDAGraph()
        with torch.cuda.graph(graph, stream=stream):
            logits = scores(token, position)
    stream.synchronize()
    # Check replay outside the capture context with a nonzero cache offset.
    with torch.cuda.amp.autocast():
        scores(weight[:3].unsqueeze(0), positions[:3])
        position.fill_(3)
        token.copy_(weight[3].view_as(token))
        expected = scores(token, position)
        graph.replay()
        torch.testing.assert_close(logits, expected, atol=0.01, rtol=0.001)
    torch.set_num_threads(1)  # Small CPU sampling tensors don't need a thread pool.

    @torch.inference_mode()
    def decode(lm_input, sampling, min_len, max_len, uuid):
        size = lm_input.shape[1]
        if size + max_len > capacity or lm_input.shape[0] != 1:
            yield from native(lm_input, sampling, min_len, max_len, uuid)
            return
        cache.reset()
        history = []
        for i in range(max_len):
            if i == 0:
                current = scores(lm_input, positions[:size])
            else:
                token.copy_(weight[history[-1]].view_as(token))
                position.fill_(size + i - 1)
                graph.replay()
                current = logits
            # RAS loops over individual probabilities. Transfer once per step.
            idx = lm.sampling_ids(current.cpu(), history, sampling, ignore_eos=i < min_len)
            if idx in lm.stop_token_ids:
                break
            yield idx
            history.append(idx)

    lm.sampling = fast_sampler(lm.sampling)
    lm.inference_wrapper = decode

