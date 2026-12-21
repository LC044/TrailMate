#!/usr/bin/env python3
"""End-to-end voice latency bench: user text -> LLM stream -> first speakable clause -> TTS first audio frame.

Works against both local LLM backends:
  --backend llama   (llama-server /v1/chat/completions, Qwen4-35B-A3B)
  --backend ollama  (Ollama /api/chat, qwen3.5:9b)
and the CosyVoice2 /tts_stream service.
"""
import argparse
import json
import queue
import struct
import threading
import time
import urllib.request

CLAUSE_ENDS = "。！？!?；;…\n，,"
STRONG_ENDS = "。！？!?…\n"

PROMPTS = [
    "康定到新都桥怎么走？",
    "今天从康定出发去新都桥，沿途有什么值得看的地方？",
    "用三句话推荐一下今天沿途的风景看点。",
]


def pick_cut(text):
    """Return (clause_or_None, sentence_or_None) newly completed inside text."""
    clause = sentence = None
    for i, ch in enumerate(text):
        seg = text[: i + 1].strip()
        if len(seg) < 4:
            continue
        if ch in STRONG_ENDS:
            clause = clause or seg
            sentence = sentence or seg
            break
        if ch in CLAUSE_ENDS and clause is None:
            clause = seg
    return clause, sentence


def llm_stream(backend, url, model, prompt, args, out_q, t0):
    """Stream LLM output; push ('clause', text, t) / ('done', info) into out_q."""
    sent_clause = False
    sent_sentence = False
    text = ""
    t_first_tok = None
    info = {}
    try:
        if backend == "llama":
            body = {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": args.max_tokens,
                "temperature": args.temperature,
                "top_p": args.top_p,
                "top_k": args.top_k,
                "stream": True,
                "stream_options": {"include_usage": True},
                "chat_template_kwargs": {"enable_thinking": False},
            }
            req = urllib.request.Request(
                url + "/v1/chat/completions",
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=args.timeout) as r:
                for raw in r:
                    line = raw.decode("utf-8", "ignore").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if obj.get("timings"):
                        info["timings"] = obj["timings"]
                    if obj.get("usage"):
                        info["usage"] = obj["usage"]
                    for ch in obj.get("choices", []):
                        d = ch.get("delta", {}) or {}
                        piece = d.get("content") or ""
                        if not piece:
                            continue
                        now = time.perf_counter() - t0
                        if t_first_tok is None:
                            t_first_tok = now
                        text += piece
                        if not sent_sentence:
                            c, s = pick_cut(text)
                            if c and not sent_clause:
                                sent_clause = True
                                out_q.put(("clause", strip_tail(c), now))
                            if s and not sent_sentence:
                                sent_sentence = True
                                out_q.put(("sentence", strip_tail(s), now))
        else:  # ollama
            body = {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "stream": True,
                "think": False,
                "keep_alive": "15m",
                "options": {
                    "num_ctx": args.num_ctx,
                    "temperature": args.temperature,
                    "top_p": args.top_p,
                    "top_k": args.top_k,
                    "num_predict": args.max_tokens,
                },
            }
            req = urllib.request.Request(
                url + "/api/chat",
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=args.timeout) as r:
                for raw in r:
                    line = raw.decode("utf-8", "ignore").strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    msg = obj.get("message") or {}
                    piece = msg.get("content") or ""
                    if piece:
                        now = time.perf_counter() - t0
                        if t_first_tok is None:
                            t_first_tok = now
                        text += piece
                        if not sent_sentence:
                            c, s = pick_cut(text)
                            if c and not sent_clause:
                                sent_clause = True
                                out_q.put(("clause", strip_tail(c), now))
                            if s and not sent_sentence:
                                sent_sentence = True
                                out_q.put(("sentence", strip_tail(s), now))
                    if obj.get("done"):
                        info["eval_count"] = obj.get("eval_count")
                        info["eval_duration_ns"] = obj.get("eval_duration")
                        info["prompt_eval_count"] = obj.get("prompt_eval_count")
                        info["prompt_eval_duration_ns"] = obj.get("prompt_eval_duration")
        info["t_first_token"] = t_first_tok
        info["t_llm_done"] = time.perf_counter() - t0
        info["text"] = text
    except Exception as exc:  # noqa: BLE001
        info["error"] = repr(exc)
    out_q.put(("done", None, None))
    out_q.put(("info", info, None))


def strip_tail(s):
    return s.rstrip("，,；;：: \t")


def tts_stream_first(tts_url, text, preset, timeout=60):
    """POST /tts_stream, return (t_first_frame, t_done, audio_seconds, chunk_seconds)."""
    body = json.dumps({"text": text, "preset": preset}).encode()
    req = urllib.request.Request(
        tts_url + "/tts_stream",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.perf_counter()
    first = done = None
    audio = 0.0
    first_audio = 0.0
    with urllib.request.urlopen(req, timeout=timeout) as response:
        while True:
            header = response.read(5)
            if len(header) != 5:
                raise ValueError("truncated stream")
            is_last, length = struct.unpack(">BI", header)
            data = response.read(length)
            now = time.perf_counter() - t0
            if first is None:
                first = now
            # WAV: 44-byte header, 16-bit mono 24k
            sec = max(0, len(data) - 44) / (24000 * 2)
            if first_audio == 0.0:
                first_audio = sec
            audio += sec
            if is_last:
                done = now
                break
    return first, done, audio, first_audio


def run_once(args, prompt, backend, url, model, preset, warm=False):
    q = queue.Queue()
    t0 = time.perf_counter()
    th = threading.Thread(target=llm_stream, args=(backend, url, model, prompt, args, q, t0), daemon=True)
    th.start()

    clause = sentence = None
    t_clause = t_sentence = None
    deadline = time.perf_counter() + args.timeout
    while time.perf_counter() < deadline:
        try:
            kind, text, ts = q.get(timeout=0.2)
        except queue.Empty:
            continue
        if kind == "clause" and clause is None:
            clause, t_clause = text, ts
            break
        if kind == "done":
            break
    llm_done_after_break = False
    tts = None
    if clause:
        tts = tts_stream_first(args.tts_url, clause, preset)
    # drain LLM to completion for decode speed
    info = {}
    while True:
        kind, payload, ts = q.get()
        if kind == "sentence" and t_sentence is None:
            t_sentence, sentence = ts, payload
        elif kind == "info":
            info = payload
            break
    th.join(timeout=1)
    e2e = (t_clause + tts[0]) if (t_clause and tts) else None
    res = {
        "prompt": prompt,
        "clause": clause,
        "t_first_token": info.get("t_first_token"),
        "t_clause": t_clause,
        "t_sentence": t_sentence,
        "tts_first": tts[0] if tts else None,
        "tts_done": tts[1] if tts else None,
        "tts_audio": tts[2] if tts else None,
        "tts_first_audio": tts[3] if tts else None,
        "e2e_first_audio": e2e,
        "t_llm_done": info.get("t_llm_done"),
        "err": info.get("error"),
    }
    if backend == "llama":
        tm = info.get("timings") or {}
        res["prompt_tok"] = tm.get("prompt_n")
        res["pred_tok"] = tm.get("predicted_n")
        res["decode_tps"] = tm.get("predicted_per_second")
        res["prefill_tps"] = tm.get("prompt_per_second")
    else:
        ec, ed = info.get("eval_count"), info.get("eval_duration_ns")
        pc, pd = info.get("prompt_eval_count"), info.get("prompt_eval_duration_ns")
        res["prompt_tok"] = pc
        res["pred_tok"] = ec
        res["decode_tps"] = (ec / (ed / 1e9)) if (ec and ed) else None
        res["prefill_tps"] = (pc / (pd / 1e9)) if (pc and pd) else None
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["llama", "ollama"], default="llama")
    ap.add_argument("--url", default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--tts-url", default="http://127.0.0.1:9880")
    ap.add_argument("--preset", default="xiaoyi")
    ap.add_argument("--num-ctx", type=int, default=32768)
    ap.add_argument("--temperature", type=float, default=0.7)
    ap.add_argument("--top-p", type=float, default=0.8)
    ap.add_argument("--top-k", type=int, default=20)
    ap.add_argument("--max-tokens", type=int, default=220)
    ap.add_argument("--timeout", type=int, default=180)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--warm", type=int, default=1)
    args = ap.parse_args()
    url = args.url or ("http://127.0.0.1:8080" if args.backend == "llama" else "http://127.0.0.1:11434")
    model = args.model or ("qwen4-35b-a3b" if args.backend == "llama" else "qwen3.5:9b")
    print(f"backend={args.backend} url={url} model={model} preset={args.preset} "
          f"temp={args.temperature} top_p={args.top_p} top_k={args.top_k}", flush=True)
    hdr = (f"{'prompt':<12} {'tok':>4} {'1stTok':>7} {'clause':>7} {'sent':>7} {'tts1st':>7} "
           f"{'E2E':>7} {'ttsAll':>7} {'audio':>6} {'dec t/s':>7}")
    print(hdr, flush=True)
    for i in range(args.warm):
        run_once(args, "你好，今天天气怎么样？", args.backend, url, model, args.preset, warm=True)
    for pi, prompt in enumerate(PROMPTS):
        for r in range(args.runs):
            res = run_once(args, prompt, args.backend, url, model, args.preset)
            if res["err"]:
                print(f"P{pi + 1}#{r + 1} ERROR: {res['err']}", flush=True)
                continue
            print(
                f"P{pi + 1}#{r + 1:<9} {str(res['prompt_tok']):>4} "
                f"{res['t_first_token']:>7.3f} {res['t_clause']:>7.3f} "
                f"{(res['t_sentence'] or -1):>7.3f} {res['tts_first']:>7.3f} "
                f"{res['e2e_first_audio']:>7.3f} {res['tts_done']:>7.3f} "
                f"{res['tts_audio']:>6.2f} {res['decode_tps'] or -1:>7.1f}",
                flush=True,
            )
            if res["clause"]:
                print(f"      clause={res['clause']!r} pred_tok={res['pred_tok']}", flush=True)


if __name__ == "__main__":
    main()