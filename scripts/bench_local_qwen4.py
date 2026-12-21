#!/usr/bin/env python3
"""Simple llama-server benchmark client (stdlib only).

Measures:
  - TTFT (time to first streamed content chunk)
  - decode speed (tokens/s) from server `timings` (preferred) or client-side
"""
import argparse
import json
import sys
import time
import urllib.request

PROMPTS = {
    "short": "用一句话解释什么是混合专家模型（MoE）。",
    "code": "用 Python 写一个带 LRU 缓存的斐波那契函数，并简要说明实现思路。",
    "prose": "写一段 400 字左右的短文，介绍川藏南线 G318 从成都到拉萨沿途的典型地貌变化。",
    "math": "一个水池有两个进水管和一个出水管。单开甲管 4 小时注满，单开乙管 6 小时注满，单开出水管 8 小时放空。三管齐开，多少小时能注满水池？请给出计算过程。",
}


def run_once(base_url: str, prompt: str, max_tokens: int, thinking: bool,
             temperature: float, top_p: float, top_k: int, presence_penalty: float,
             timeout: int = 600):
    url = base_url.rstrip("/") + "/v1/chat/completions"
    body = {
        "model": "qwen4-35b-a3b",
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": temperature,
        "top_p": top_p,
        "top_k": top_k,
        "presence_penalty": presence_penalty,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": thinking},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.perf_counter()
    ttft = None
    first_any = None
    chunks = 0
    text_len = 0
    timings = None
    usage = None
    reasoning_len = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        for raw in resp:
            line = raw.decode("utf-8", errors="ignore").strip()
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
            if obj.get("usage"):
                usage = obj["usage"]
            for ch in obj.get("choices", []):
                delta = ch.get("delta", {}) or {}
                piece = delta.get("content") or ""
                rpiece = delta.get("reasoning_content") or ""
                if piece or rpiece:
                    now = time.perf_counter()
                    if first_any is None:
                        first_any = now - t0
                    if piece and ttft is None:
                        ttft = now - t0
                    chunks += 1
                    text_len += len(piece)
                    reasoning_len += len(rpiece)
    total = time.perf_counter() - t0
    return {
        "total_s": total,
        "ttft_content_s": ttft,
        "ttft_any_s": first_any,
        "chunks": chunks,
        "content_chars": text_len,
        "reasoning_chars": reasoning_len,
        "timings": timings,
        "usage": usage,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8080")
    ap.add_argument("--thinking", action="store_true", help="enable thinking mode")
    ap.add_argument("--max-tokens", type=int, default=512)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--prompt", default="prose")
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--top-p", type=float, default=0.9)
    ap.add_argument("--top-k", type=int, default=20)
    ap.add_argument("--presence-penalty", type=float, default=0.0)
    args = ap.parse_args()

    prompt = PROMPTS.get(args.prompt, args.prompt)
    print(f"== prompt={args.prompt} thinking={args.thinking} max_tokens={args.max_tokens} "
          f"temp={args.temperature} runs={args.runs}")
    for i in range(args.runs):
        r = run_once(args.base_url, prompt, args.max_tokens, args.thinking,
                     args.temperature, args.top_p, args.top_k, args.presence_penalty)
        t = r["timings"] or {}
        dec = t.get("predicted_per_second")
        pp = t.get("prompt_per_second")
        pn = t.get("predicted_n")
        pm = t.get("prompt_n")
        ttft = r["ttft_content_s"]
        if ttft is None:
            ttft = r["ttft_any_s"]
        draft = ""
        if t.get("draft_n"):
            dn, da = t.get("draft_n"), t.get("draft_n_accepted", 0)
            draft = f" | draft={dn} accept={da} ({da/dn*100:.0f}%)" if dn else ""
        print(f"run{i+1}: decode={dec and round(dec,1)} tok/s | prefill={pp and round(pp,1)} tok/s "
              f"| prompt_n={pm} | predicted_n={pn} | ttft={ttft and round(ttft,2)}s "
              f"| total={round(r['total_s'],2)}s | reason_chars={r['reasoning_chars']} "
              f"content_chars={r['content_chars']}{draft}")
        if not t:
            print("   (no timings in response; usage=%s)" % (r["usage"],))


if __name__ == "__main__":
    sys.exit(main())