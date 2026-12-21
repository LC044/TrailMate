#!/usr/bin/env python3
"""OpenAI /v1/chat/completions streaming benchmark for llama-server (TTFT + decode + prefill).

Same prompt set / parameters as bench_ollama_full.py so numbers are comparable with Ollama runs.
"""
import argparse
import json
import random
import time
import urllib.request

BASE = "http://127.0.0.1:8080"
CN = ("春天的高原上，冰雪消融，溪水沿着山谷缓缓流下，牧民赶着牦牛群穿过草甸。"
      "远处的雪山在晨光里泛着金色，路边的经幡在风中猎猎作响，空气稀薄而清冽。"
      "旅人停下脚步，把相机对准了山谷尽头那片尚未融化的冰川，记录下此刻的海拔与坐标。")

PROMPTS = {
    "code": "用 Python 写一个带 LRU 缓存的斐波那契函数，并简要说明实现思路。",
    "prose": "写一段 400 字左右的短文，介绍川藏南线 G318 从成都到拉萨沿途的典型地貌变化。",
    "math": "一个水池有两个进水管和一个出水管。单开甲管 4 小时注满，单开乙管 6 小时注满，单开出水管 8 小时放空。三管齐开，多少小时能注满水池？请给出计算过程。",
    "short": "用一句话解释什么是混合专家模型（MoE）。",
}


def make_prompt(target_chars: int, seed: int) -> str:
    rnd = random.Random(seed)
    head = f"[编号{seed}] 请阅读以下材料后回答：这段材料描述的主要季节是什么？\n\n"
    body, n = [], 0
    while n < target_chars:
        paras = []
        for _ in range(8):
            parts = CN.split("。")
            rnd.shuffle(parts)
            paras.append("。".join(parts) + f"（记录编号{rnd.randint(1000,9999)}）")
        block = "\n".join(paras)
        body.append(block)
        n += len(block)
    return head + "".join(body) + "\n\n问题：主要季节是什么？请用一个词回答。"


def chat(base, model, prompt, think, temperature, top_p, top_k, num_predict, timeout):
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": num_predict,
        "temperature": temperature,
        "top_p": top_p,
        "top_k": top_k,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": think},
    }
    req = urllib.request.Request(base + "/v1/chat/completions",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.perf_counter()
    t_any = t_content = None
    timings = {}
    with urllib.request.urlopen(req, timeout=timeout) as r:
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
                if (d.get("content") or "") or (d.get("reasoning_content") or ""):
                    now = time.perf_counter() - t0
                    if t_any is None:
                        t_any = now
                    if (d.get("content") or "") and t_content is None:
                        t_content = now
    return {"t_any": t_any, "t_content": t_content, "timings": timings}


def show(tag, r):
    tm = r["timings"]
    pe_n = tm.get("prompt_n", 0)
    ev_n = tm.get("predicted_n", 0)
    print(f"{tag:<34} ttft={r['t_any'] and round(r['t_any'],3):>6}s "
          f"first_ans={(r['t_content'] and round(r['t_content'],3)) or '-':>6} "
          f"| prompt_n={pe_n:>6} prefill={tm.get('prompt_per_second', 0):>7.0f} tok/s "
          f"| gen_n={ev_n:>4} decode={tm.get('predicted_per_second', 0):>6.1f} tok/s", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="minicpm47-35b-a3b")
    ap.add_argument("--base", default=BASE)
    ap.add_argument("--mode", choices=["decode", "ttft", "all"], default="all")
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--timeout", type=int, default=600)
    a = ap.parse_args()

    chat(a.base, a.model, PROMPTS["short"], False, 0.0, 0.9, 20, 8, a.timeout)

    if a.mode in ("decode", "all"):
        print(f"=== decode benchmarks (llama-server): {a.model}")
        for name, max_tok in (("short", 128), ("code", 512), ("prose", 512), ("math", 256)):
            for i in range(a.runs):
                r = chat(a.base, a.model, PROMPTS[name], False, 0.0, 0.9, 20, max_tok, a.timeout)
                show(f"non-think {name} #{i+1}", r)
        for i in range(a.runs):
            r = chat(a.base, a.model, PROMPTS["code"], True, 1.0, 0.95, 20, 512, a.timeout)
            show(f"think code #{i+1}", r)

    if a.mode in ("ttft", "all"):
        print(f"=== TTFT benchmarks (llama-server): {a.model}")
        for size in (150, 1500, 4000, 8000, 16000, 30000):
            for i in range(a.runs):
                p = make_prompt(size, size * 10 + i + 1)
                r = chat(a.base, a.model, p, False, 0.0, 0.9, 20, 8, a.timeout)
                show(f"ttft chars={size} #{i+1}", r)


if __name__ == "__main__":
    main()