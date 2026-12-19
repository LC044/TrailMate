import asyncio

import pytest
from PIL import Image

from app.sensors.camera_rig import CameraRigService


def test_hud_separates_camera_from_replay(tmp_path):
    rig = CameraRigService(tmp_path)
    assert rig.hud_camera_status() == {"live": [], "offline": [], "replay": []}
    rig._uvc_tasks = dict.fromkeys(["front", "left"])
    rig._video_status["right"] = {"active": True}
    rig._live_uvc_slots.update(["front", "right"])
    assert rig.hud_camera_status() == {"live": ["front"], "offline": ["left"], "replay": ["right"]}
    rig._video_status["right"]["active"] = False
    rig._live_uvc_slots.add("left")
    assert rig.hud_camera_status() == {"live": ["front", "left"], "offline": [], "replay": []}


@pytest.mark.asyncio
async def test_preview_shares_capture_and_releases_last_viewer(tmp_path):
    rig = CameraRigService(tmp_path, slot_mapping={"front": "0", "left": "1"})
    rig.inject_external_frame("front", Image.new("RGB", (32, 32), "red"))
    first = rig.preview_stream("front")
    second = rig.preview_stream("front")
    red = await anext(first)
    assert red.startswith(b"--frame\r\nContent-Type: image/jpeg")
    assert await anext(second) == red
    assert rig._viewers == {"front": 2}
    await first.aclose()
    assert rig._viewers == {"front": 1}
    pending = asyncio.create_task(anext(second))
    await asyncio.sleep(0)
    assert not pending.done()
    rig.inject_external_frame("front", Image.new("RGB", (32, 32), "blue"))
    assert await asyncio.wait_for(pending, 1) != red
    await second.aclose()
    assert not rig._viewers
