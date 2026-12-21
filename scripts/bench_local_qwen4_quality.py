#!/usr/bin/env python3
"""Side-by-side quality probe: run fixed prompts against llama-server or Ollama, save answers + timings."""
import argparse
import base64
import json
import time
import urllib.request

PROMPTS = [
    ("math", "从康定到理塘大约 280 公里。我的车满载百公里油耗 10 升，油箱 55 升，出发时油表还剩四分之一。如果中途不加油，能直接开到理塘吗？还差多少油？"),
    ("instruct", "请给第一次自驾川藏南线的朋友 5 条实用注意事项，每条一句话，总共不超过 120 字。"),
    ("knowledge", "高原上煮饭为什么用普通电饭煲不容易煮熟？请用两句话解释。"),
    ("writing", "写一段约 120 字的新都桥秋景解说词，口语化，适合车载语音播报。"),
    ("vision", "这三张照片是我今天自驾路上拍的。请逐张描述画面内容，并分别给出一条驾驶或游览提醒。"),
]
VISION_IMGS = [r"D:\AI\test_photos\p1_duoshan.jpg", r"D:\AI\test_photos\p2_xinduqiao.jpg", r"D:\AI\test_photos\p3_wandao.jpg"]


def post_stream(url, body, timeout=600):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.perf_counter()
    text = ""
    ttft = None
    prefill_tps = decode_tps = prompt_n = pred_n = None
    with urllib.request.urlopen(req, timeout=timeout) as r:
        for raw in r:
            line = raw.decode("utf-8", "ignore").strip()
            if not line:
                continue
            if line.startswith("data:"):
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                tm = obj.get("timings") or {}
                if tm:
                    prompt_n = tm.get("prompt_n"); pred_n = tm.get("predicted_n")
                    prefill_tps = tm.get("prompt_per_second"); decode_tps = tm.get("predicted_per_second")
                piece = ((obj.get("choices") or [{}])[0].get("delta") or {}).get("content") or ""
                if piece:
                    if ttft is None:
                        ttft = time.perf_counter() - t0
                    text += piece
            else:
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
                    ec, ed = obj.get("eval_count"), obj.get("eval_duration")
                    pc, pd = obj.get("prompt_eval_count"), obj.get("prompt_eval_duration")
                    prompt_n, pred_n = pc, ec
                    prefill_tps = pc / (pd / 1e9) if (pc and pd) else None
                    decode_tps = ec / (ed / 1e9) if (ec and ed) else None
    return {"text": text, "ttft": ttft, "total": time.perf_counter() - t0, "prompt_n": prompt_n,
            "pred_n": pred_n, "prefill_tps": prefill_tps, "decode_tps": decode_tps}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["llama", "ollama"], required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="")
    ap.add_argument("--model", default=None)
    a = ap.parse_args()
    out = {}
    for name, prompt in PROMPTS:
        if a.only and name not in a.only.split(","):
            continue
        if a.backend == "llama":
            content = [{"type": "text", "text": prompt}]
            if name == "vision":
                content = []
                for p in VISION_IMGS:
                    b = base64.b64encode(open(p, "rb").read()).decode()
                    content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b}})
                content.append({"type": "text", "text": prompt})
            body = {"model": (a.model or "qwen4-35b-a3b"), "messages": [{"role": "user", "content": content}],
                    "max_tokens": 400, "temperature": 0.7, "top_p": 0.8, "top_k": 20, "stream": True,
                    "chat_template_kwargs": {"enable_thinking": False}}
            res = post_stream("http://127.0.0.1:8080/v1/chat/completions", body)
        else:
            msg = {"role": "user", "content": prompt}
            if name == "vision":
                msg["images"] = [base64.b64encode(open(p, "rb").read()).decode() for p in VISION_IMGS]
            body = {"model": "qwen3.5:9b", "messages": [msg], "stream": True, "think": False, "keep_alive": "15m",
                    "options": {"num_ctx": 32768, "temperature": 0.7, "top_p": 0.8, "top_k": 20, "num_predict": 400}}
            res = post_stream("http://127.0.0.1:11434/api/chat", body)
        out[name] = res
        print(f"[{a.backend}] {name}: ttft={res['ttft'] or -1:.3f}s total={res['total']:.2f}s "
              f"pred={res['pred_n']} dec={res['decode_tps'] or -1:.1f} t/s", flush=True)
    json.dump(out, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("saved", a.out, flush=True)


if __name__ == "__main__":
    main()