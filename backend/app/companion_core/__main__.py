"""Text host for the portable companion. No imports from the TrailMate runtime."""

import argparse
import json
import sys
import tempfile
import time
from datetime import date
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

from . import Companion
from .cues import CHANGE_TOPIC
from .presence import CARDS, LISTENING


def save_state(path, state):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as dest:
        temp = Path(dest.name)
        dest.write(json.dumps(state, ensure_ascii=False).encode())
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def local_reply(model, messages):
    payload = {
        "model": model,
        "messages": messages,
        "think": False,
        "stream": False,
        "options": {"num_predict": 100, "temperature": 0.55},
    }
    request = Request(
        "http://127.0.0.1:11434/api/chat",
        json.dumps(payload).encode(),
        {"Content-Type": "application/json"},
    )
    with build_opener(ProxyHandler({})).open(request, timeout=30) as response:
        return json.load(response)["message"]["content"].strip()


def main():
    parser = argparse.ArgumentParser(
        description="与单人数字旅伴聊天，输入 /quit 离开。"
    )
    parser.add_argument("--persona", choices=CARDS, default="lively_cute")
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument(
        "--rules-only", action="store_true", help="只运行内核，完全不访问模型"
    )
    parser.add_argument(
        "--state", type=Path, help="可选，保存已说过的创意编号和配色选择"
    )
    parser.add_argument(
        "--trace", action="store_true", help="用 JSON 行显示回复来源和短时情绪"
    )
    args = parser.parse_args()
    mind = Companion(args.persona)
    if args.state and args.state.exists():
        try:
            mind.restore(json.loads(args.state.read_text(encoding="utf-8-sig")))
        except (OSError, ValueError):
            parser.error("无法加载这份进度，原文件保持不变。")
    history = []
    if sys.stdin.isatty():
        print("试试问“你最近在忙什么？”或输入 /quit 离开。")
    for raw in sys.stdin:
        text = raw.removeprefix("\ufeff").strip()
        if text == "/quit":
            break
        if not text:
            continue
        day, now = date.today().toordinal(), time.monotonic()
        if CHANGE_TOPIC.fullmatch(text):
            history.clear()
        before = mind.checkpoint()
        line = mind.respond(text, day, now)
        if before != mind.checkpoint():
            history.clear()
        source = "core"
        if (
            mind.presence.current(now) == "care"
            or mind.paused
            or mind.quiet_until > now
        ):
            history.clear()
        system = mind.instructions(text, day, now)
        user = {"role": "user", "content": text}
        if not line and system and not args.rules_only:
            try:
                line = local_reply(
                    args.model, [{"role": "system", "content": system}, *history, user]
                )
                source = args.model
                if line:
                    draft = line
                    line = mind.phrase(draft, text, day, now)
                    if line != draft:
                        source += "+local_filter"
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                print("本地模型暂不可用，继续使用内核。", file=sys.stderr)
        if not line:
            if mind.presence.current(now) == "care":
                line = LISTENING[args.persona]
                source = "fallback"
            else:
                if args.trace:
                    print(json.dumps({"source": "silent", "reply": None}), flush=True)
                continue
        if args.trace:
            print(
                json.dumps(
                    {
                        "source": source,
                        "reply": line,
                        "feeling": mind.feeling(day, now),
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
        else:
            print(line, flush=True)
        history = [*history, user, {"role": "assistant", "content": line}][-8:]
        mind.confirm(line, day, time.monotonic())
        if args.state and before != mind.checkpoint():
            try:
                save_state(args.state, mind.checkpoint())
            except OSError:
                print("进度暂时只留在本次会话中。", file=sys.stderr)


if __name__ == "__main__":
    main()
