"""Windows login helper for the NAS. Launch via the CosyVoice venv pythonw."""

import argparse
import ipaddress
import json
import logging
import msvcrt
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "data" / "gpu-service"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--nas", type=ipaddress.IPv4Address, required=True)
    parser.add_argument("--model", default="qwen3.5:9b")
    args = parser.parse_args()
    LOG.mkdir(parents=True, exist_ok=True)
    lock = (LOG / "login.lock").open("a+b")
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return
    logging.basicConfig(
        filename=LOG / "login.log", level=logging.INFO, format="%(asctime)s %(message)s"
    )
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    warm = urllib.request.Request(
        "http://127.0.0.1:11434/api/generate",
        data=json.dumps(
            {"model": args.model, "stream": False, "keep_alive": "10m"}
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    child = None
    next_warm = next_start = 0
    while True:
        now = time.monotonic()
        if (child is None or child.poll() is not None) and now >= next_start:
            next_start = now + 60
            try:
                with http.open("http://127.0.0.1:9880/health", timeout=2) as response:
                    logger.info(
                        "Existing TTS service: %s", json.load(response).get("engine")
                    )
            except urllib.error.HTTPError as exc:
                logger.warning("Port 9880 busy: %s", exc.code)
            except OSError:
                with (LOG / "cosy.log").open("wb") as log:
                    child = subprocess.Popen(
                        [
                            str(Path(sys.executable).with_name("python.exe")),
                            "-u",
                            str(ROOT / "scripts/cosyvoice_server.py"),
                            "--allow-client",
                            str(args.nas),
                        ],
                        cwd=ROOT,
                        env=dict(os.environ, PYTHONUTF8="1"),
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        stdin=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                logger.info("Started CosyVoice pid=%d", child.pid)
        if now >= next_warm:
            try:
                with http.open(warm, timeout=60) as response:
                    if not json.load(response).get("done"):
                        raise ValueError("Ollama not ready")
                if not next_warm:
                    logger.info("Loaded %s", args.model)
                next_warm = now + 180
            except (OSError, ValueError) as exc:
                logger.warning("Ollama warmup: %s", type(exc).__name__)
                next_warm = now + 30
        time.sleep(10)


if __name__ == "__main__":
    main()
