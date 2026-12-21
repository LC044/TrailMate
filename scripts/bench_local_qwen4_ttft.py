#!/usr/bin/env python3
"""TTFT benchmark for llama-server (streaming SSE)."""
import argparse, json, random, string, sys, time, urllib.request

BASE = "http://127.0.0.1:8080"
CN = ("春天的高原上，冰雪消融，溪水沿着山谷缓缓流下，牧民赶着牦牛群穿过草甸。"
      "远处的雪山在晨光里泛着金色，路边的经幡在风中猎猎作响，空气稀薄而清冽。"
      "旅人停下脚步，把相机对准了山谷尽头那片尚未融化的冰川，记录下此刻的海拔与坐标。")


def make_prompt(target_chars: int, seed: int) -> str:
    rnd = random.Random(seed)
    head = f"[编号{seed}] 请阅读以下材料后回答：这段材料描述的主要季节是什么？\n\n"
    body = []
    n = 0
    while n < target_chars:
        paras = []
        for _ in range(8):
            # randomize sentence order a bit so each prompt is unique
            parts = CN.split("。")
            rnd.shuffle(parts)
            paras.append("。".join(parts) + f"（记录编号{rnd.randint(1000,9999)}）")
        block = "\n".join(paras)
        body.append(block)
        n += len(block)
    return head + "".join(body) + "\n\n问题：主要季节是什么？请用一个词回答。"


def run_once(prompt: str, max_tokens: int, thinking: bool, timeout: int = 600):
    body = {
        "model": "qwen4-35b-a3b",
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": thinking},
    }
    req = urllib.request.Request(BASE + "/v1/chat/completions",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.perf_counter()
    t_first = t_content = None
    timings = usage = None
    done_t = None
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
            if obj.get("usage"):
                usage = obj["usage"]
            for ch in obj.get("choices", []):
                d = ch.get("delta", {}) or {}
                txt = (d.get("content") or "") + (d.get("reasoning_content") or "")
                if txt:
                    now = time.perf_counter() - t0
                    if t_first is None:
                        t_first = now
                    if (d.get("content") or "") and t_content is None:
                        t_content = now
    return {"t_first": t_first, "t_content": t_content, "timings": timings, "usage": usage}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sizes", default="150,1500,4000,8000,16000,30000", help="target prompt chars")
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--max-tokens", type=int, default=16)
    ap.add_argument("--thinking", action="store_true")
    ap.add_argument("--warmup", action="store_true", default=True)
    a = ap.parse_args()

    # warm-up request (excluded)
    run_once(make_prompt(100, 1), 8, a.thinking)
    print(f"thinking={a.thinking} max_tokens={a.max_tokens}")
    print(f"{'target_chars':>12} | {'prompt_tok':>10} | {'TTFT_1st(s)':>11} | {'TTFT_ans(s)':>11} | {'prefill_t/s':>11} | {'gen_t/s':>8}")
    for size in [int(x) for x in a.sizes.split(",")]:
        rows = []
        for i in range(a.runs):
            seed = size * 10 + i + 1
            p = make_prompt(size, seed)
            r = run_once(p, a.max_tokens, a.thinking)
            t = r["timings"] or {}
            rows.append((t.get("prompt_n"), r["t_first"], r["t_content"],
                         t.get("prompt_per_second"), t.get("predicted_per_second")))
        for pn, tf, tc, pp, dec in rows:
            print(f"{size:>12} | {pn if pn else '-':>10} | {tf if tf else -1:>11.3f} | "
                  f"{(tc if tc else -1):>11.3f} | {pp if pp else -1:>11.1f} | {dec if dec else -1:>8.1f}")


if __name__ == "__main__":
    main()