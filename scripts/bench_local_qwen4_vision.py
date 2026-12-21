#!/usr/bin/env python3
"""Vision latency bench: N images + text -> LLM stream (TTFT / prefill / decode / total).

backend=llama  : llama-server /v1/chat/completions (OpenAI image_url data URI)
backend=ollama : Ollama /api/chat (images base64 field)
"""
import argparse
import base64
import json
import time
import urllib.request


def b64(path):
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


def run_llama(url, model, images_b64, prompt, args):
    content = []
    for b in images_b64:
        content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b}})
    content.append({"type": "text", "text": prompt})
    body = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "max_tokens": args.max_tokens,
        "temperature": args.temperature,
        "top_p": args.top_p,
        "top_k": args.top_k,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": False},
    }
    req = urllib.request.Request(url + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.perf_counter()
    ttft = None
    text = ""
    timings = {}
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
                timings = obj["timings"]
            for ch in obj.get("choices", []):
                d = ch.get("delta", {}) or {}
                piece = d.get("content") or ""
                if piece:
                    if ttft is None:
                        ttft = time.perf_counter() - t0
                    text += piece
    total = time.perf_counter() - t0
    return {
        "ttft": ttft, "total": total, "text": text,
        "prompt_n": timings.get("prompt_n"), "pred_n": timings.get("predicted_n"),
        "prefill_tps": timings.get("prompt_per_second"), "decode_tps": timings.get("predicted_per_second"),
    }


def run_ollama(url, model, images_b64, prompt, args):
    msg = {"role": "user", "content": prompt}
    if images_b64:
        msg["images"] = images_b64
    body = {
        "model": model,
        "messages": [msg],
        "stream": True,
        "think": False,
        "keep_alive": "15m",
        "options": {"num_ctx": args.num_ctx, "temperature": args.temperature, "top_p": args.top_p,
                    "top_k": args.top_k, "num_predict": args.max_tokens},
    }
    req = urllib.request.Request(url + "/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.perf_counter()
    ttft = None
    text = ""
    fin = {}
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
                if ttft is None:
                    ttft = time.perf_counter() - t0
                text += piece
            if obj.get("done"):
                fin = obj
    total = time.perf_counter() - t0
    ec, ed = fin.get("eval_count"), fin.get("eval_duration")
    pc, pd = fin.get("prompt_eval_count"), fin.get("prompt_eval_duration")
    return {
        "ttft": ttft, "total": total, "text": text,
        "prompt_n": pc, "pred_n": ec,
        "prefill_tps": (pc / (pd / 1e9)) if (pc and pd) else None,
        "decode_tps": (ec / (ed / 1e9)) if (ec and ed) else None,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["llama", "ollama"], default="ollama")
    ap.add_argument("--url", default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--images", nargs="*", default=[])
    ap.add_argument("--prompt", default="请逐张描述这三张照片的画面内容。")
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--num-ctx", type=int, default=32768)
    ap.add_argument("--max-tokens", type=int, default=300)
    ap.add_argument("--temperature", type=float, default=0.7)
    ap.add_argument("--top-p", type=float, default=0.8)
    ap.add_argument("--top-k", type=int, default=20)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--show", action="store_true")
    a = ap.parse_args()
    url = a.url or ("http://127.0.0.1:8080" if a.backend == "llama" else "http://127.0.0.1:11434")
    model = a.model or ("qwen4-35b-a3b" if a.backend == "llama" else "qwen3.5:9b")
    imgs = [b64(p) for p in a.images]
    print(f"backend={a.backend} model={model} images={len(imgs)} sizes={[len(i)//1024 for i in imgs]}KB", flush=True)
    for r in range(a.runs):
        fn = run_ollama if a.backend == "ollama" else run_llama
        t = time.perf_counter()
        res = fn(url, model, imgs, a.prompt, a)
        print(f"run{r+1}: ttft={res['ttft']:.3f}s total={res['total']:.3f}s prompt_n={res['prompt_n']} "
              f"pred_n={res['pred_n']} prefill={res['prefill_tps'] or -1:.0f} t/s decode={res['decode_tps'] or -1:.1f} t/s",
              flush=True)
        if a.show and r == a.runs - 1:
            print("-----ANSWER-----", flush=True)
            print(res["text"], flush=True)
            print("-----END-----", flush=True)


if __name__ == "__main__":
    main()