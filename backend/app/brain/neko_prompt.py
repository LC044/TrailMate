"""Run with N.E.K.O.'s interpreter. Only build the prompt, never call its providers."""

import asyncio
import contextlib
import json
import os
import sys
import tempfile
from pathlib import Path


async def render(lines):
    from config.prompts._gender import prompt_character
    from memory.facts import FactStore
    from utils.language_utils import language_context
    from utils.llm_client import convert_to_messages

    store = FactStore()
    if (
        not Path(store._config_manager.memory_dir)
        .resolve()
        .is_relative_to(Path(os.environ["NEKO_STORAGE_SELECTED_ROOT"]).parent.resolve())
    ):
        raise RuntimeError("Unexpected storage root")
    prompts = []

    async def capture(prompt, *args, **kwargs):
        prompts.append(prompt)
        return []

    store._allm_call_with_retries = capture
    with language_context("zh-CN"), prompt_character("YUI"):
        await store._allm_extract_facts(
            "YUI",
            convert_to_messages([{"role": "user", "content": t} for t in lines]),
            speaker_label="车主",
            treat_malformed_as_failure=True,
        )
    return prompts[0]


if __name__ == "__main__":
    sys.path.insert(0, os.getcwd())
    lines = json.loads(sys.stdin.buffer.read().decode("utf8"))
    with (
        tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root,
        contextlib.redirect_stdout(sys.stderr),
    ):
        for key in ("NEKO_STORAGE_SELECTED_ROOT", "NEKO_STORAGE_ANCHOR_ROOT"):
            folder = Path(root) / key
            folder.mkdir()
            os.environ[key] = str(folder)
        os.environ.update(
            NEKO_CLOUDSAVE_DISABLED="1", VECTORS_ENABLED="0", NEKO_VECTORS_ENABLED="0"
        )
        result = asyncio.run(render(lines))
    sys.stdout.buffer.write(json.dumps(result).encode("ascii"))
