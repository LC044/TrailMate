#!/usr/bin/env python3
"""Voice E2E latency with images: N photos + text -> LLM stream -> first clause -> CosyVoice TTS first frame."""
import argparse
import base64
import json
import queue
import threading
import time
import urllib.request

from bench_e2e import pick_cut, strip_tail, tts_stream_first


def llm_thread(backend, url, model, images, prompt, args, q, t0):
    text = ""
    t_first_tok = None
    sent_clause = sent_sentence = False
    info = {}
    try:
        if backend == "llama":
            content = []
            for b in images:
                content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b}})
            content.append({"type": "text", "text": prompt})
            body = {"model": model, "messages": [{"role": "user", "content": content}],
                    "max_tokens": args.max_tokens, "temperature": args.temperature, "top_p": args.top_p,
                    "top_k": args.top_k, "stream": True, "stream_options": {"include_usage": True},
                    "chat_template_kwargs": {"enable_thinking": False}}
            req = urllib.request.Request(url + "/v1/chat/completions", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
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
                    tm = obj.get("timings") or {}
                    if tm:
                        info["timings"] = tm
                    piece = ((obj.get("choices") or [{}])[0].get("delta") or {}).get("content") or ""
                    if piece:
                        now = time.perf_counter() - t0
                        if t_first_tok is None:
                            t_first_tok = now
                        text += piece
                        if not sent_sentence:
                            c, s = pick_cut(text)
                            if c and not sent_clause:
                                sent_clause = True
                                q.put(("clause", strip_tail(c), now))
                            if s and not sent_sentence:
                                sent_sentence = True
                                q.put(("sentence", strip_tail(s), now))
        else:
            msg = {"role": "user", "content": prompt}
            if images:
                msg["images"] = images
            body = {"model": model, "messages": [msg], "stream": True, "think": False, "keep_alive": "15m",
                    "options": {"num_ctx": args.num_ctx, "temperature": args.temperature, "top_p": args.top_p,
                                "top_k": args.top_k, "num_predict": args.max_tokens}}
            req = urllib.request.Request(url + "/api/chat", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=args.timeout) as r:
                for raw in r:
                    line = raw.decode("utf-8", "ignore").strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    piece = (obj.get("message") or {}).get("content") or ""
                    if piece:
                        now = time.perf_counter() - t0
                        if t_first_tok is None:
                            t_first_tok = now
                        text += piece
                        if not sent_sentence:
                            c, s = pick_cut(text)
                            if c and not sent_clause:
                                sent_clause = True
                                q.put(("clause", strip_tail(c), now))
                            if s and not sent_sentence:
                                sent_sentence = True
                                q.put(("sentence", strip_tail(s), now))
                    if obj.get("done"):
                        ec, ed = obj.get("eval_count"), obj.get("eval_duration")
                        pc, pd = obj.get("prompt_eval_count"), obj.get("prompt_eval_duration")
                        info["timings"] = {"prompt_n": pc, "predicted_n": ec,
                                           "predicted_per_second": (ec / (ed / 1e9)) if (ec and ed) else None,
                                           "prompt_per_second": (pc / (pd / 1e9)) if (pc and pd) else None}
        info["t_first_token"] = t_first_tok
        info["t_llm_done"] = time.perf_counter() - t0
    except Exception as exc:  # noqa: BLE001
        info["error"] = repr(exc)
    q.put(("done", None, None))
    q.put(("info", info, None))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["llama", "ollama"], required=True)
    ap.add_argument("--model", default=None)
    ap.add_argument("--images", nargs="*", default=[])
    ap.add_argument("--prompt", default="这三张照片是我今天自驾路上拍的。请逐张描述画面内容，并分别给出一条驾驶或游览提醒。")
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--preset", default="xiaoyi")
    ap.add_argument("--tts-url", default="http://127.0.0.1:9880")
    ap.add_argument("--num-ctx", type=int, default=32768)
    ap.add_argument("--max-tokens", type=int, default=300)
    ap.add_argument("--temperature", type=float, default=0.7)
    ap.add_argument("--top-p", type=float, default=0.8)
    ap.add_argument("--top-k", type=int, default=20)
    ap.add_argument("--timeout", type=int, default=600)
    a = ap.parse_args()
    url = "http://127.0.0.1:8080" if a.backend == "llama" else "http://127.0.0.1:11434"
    model = a.model or ("qwen4-35b-a3b" if a.backend == "llama" else "qwen3.5:9b")
    imgs = [base64.b64encode(open(p, "rb").read()).decode() for p in a.images]
    print(f"backend={a.backend} model={model} images={len(imgs)} preset={a.preset}", flush=True)
    for r in range(a.runs):
        q = queue.Queue()
        t0 = time.perf_counter()
        th = threading.Thread(target=llm_thread, args=(a.backend, url, model, imgs, a.prompt, a, q, t0), daemon=True)
        th.start()
        clause = t_clause = None
        deadline = time.perf_counter() + a.timeout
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
        tts = None
        if clause:
            tts = tts_stream_first(a.tts_url, clause, a.preset)
        info = {}
        while True:
            kind, payload, ts = q.get()
            if kind == "info":
                info = payload
                break
        th.join(timeout=1)
        tm = info.get("timings") or {}
        e2e = (t_clause + tts[0]) if (t_clause and tts) else None
        print(f"run{r + 1}: ttft={info.get('t_first_token') or -1:.3f}s clause={t_clause or -1:.3f}s "
              f"tts1st={tts[0] if tts else -1:.3f}s E2E_first_audio={e2e or -1:.3f}s tts_done={tts[1] if tts else -1:.2f}s "
              f"tts_audio={tts[2] if tts else -1:.2f}s total_llm={info.get('t_llm_done') or -1:.2f}s "
              f"prompt_n={tm.get('prompt_n')} dec={tm.get('predicted_per_second') or -1:.1f} t/s", flush=True)
        if clause:
            print(f"      clause={clause!r}", flush=True)


if __name__ == "__main__":
    main()