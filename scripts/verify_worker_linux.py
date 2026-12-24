"""Exercise the frozen worker in a clean Linux container with synthetic inputs."""

import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1] / "agent_worker"


def main():
    with TemporaryDirectory(prefix="trailmate-linux-") as tmp:
        for file in ("pyproject.toml", "uv.lock", "runner.py", "approval_graph.py"):
            shutil.copyfile(ROOT / file, Path(tmp) / file)
        shutil.copytree(ROOT / "skills", Path(tmp) / "skills")
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--mount",
                f"type=bind,source={tmp},target=/worker,readonly",
                "--workdir",
                "/worker",
                "--env",
                "UV_PROJECT_ENVIRONMENT=/tmp/venv",
                "python:3.12-slim-bookworm",
                "sh",
                "-ec",
                (
                    "python -m pip install --no-cache-dir --disable-pip-version-check -q uv && "
                    "uv sync --frozen --no-dev --no-install-project && "
                    "/tmp/venv/bin/python -I -X utf8 runner.py --shadow && "
                    "echo 'Linux worker check passed'"
                ),
            ],
            check=True,
        )


if __name__ == "__main__":
    main()
