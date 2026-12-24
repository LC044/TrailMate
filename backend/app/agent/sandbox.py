"""No mounts, shell, network or dynamic code. Only a pinned first-party GPX job."""

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

from .track import VERSION

IMAGE = "python@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc"
SCRIPT = "3a4d567ca662c0977473cf3f11e66ddf5a2cba9181678ee7c0fe0ff0d0b183d0"


def script():
    text = Path(__file__).with_name("track.py").read_text("utf8")
    if hashlib.sha256(text.encode()).hexdigest() != SCRIPT:
        raise ValueError("SCRIPT_VERSION")
    return text


async def analyze(gpx, timeout=60):
    if len(gpx) > 64 * 1024 * 1024 or b"<!DOCTYPE" in gpx.upper():
        raise ValueError("INPUT_LIMIT")
    docker = shutil.which("docker")
    if not docker:
        raise OSError("NO_SANDBOX")
    name = "trailmate-" + uuid4().hex
    proc = await asyncio.create_subprocess_exec(
        docker,
        "run",
        "--name",
        name,
        "--rm",
        "--pull",
        "never",
        "--network",
        "none",
        "--read-only",
        "--user",
        "65534:65534",
        "--security-opt",
        "no-new-privileges",
        "--cap-drop",
        "ALL",
        "--cpus",
        "0.10",
        "--memory",
        "512m",
        "--memory-swap",
        "512m",
        "--pids-limit",
        "64",
        "--ulimit",
        "fsize=268435456:268435456",
        "--log-driver",
        "none",
        "-i",
        IMAGE,
        "python",
        "-I",
        "-B",
        "-c",
        script(),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        **(
            {
                "creationflags": subprocess.BELOW_NORMAL_PRIORITY_CLASS
                | subprocess.CREATE_NO_WINDOW
            }
            if os.name == "nt"
            else {}
        ),
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(gpx), timeout=timeout)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
            cleanup = await asyncio.create_subprocess_exec(
                docker,
                "rm",
                "-f",
                name,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                await asyncio.wait_for(cleanup.wait(), timeout=5)
            except TimeoutError:
                cleanup.kill()
                await cleanup.wait()
    if proc.returncode or len(stdout) > 1048576:
        raise OSError("SANDBOX_FAILURE")
    report = json.loads(stdout)
    if report["version"] != VERSION or not isinstance(report["days"], dict):
        raise ValueError("INVALID_REPORT")
    return report
