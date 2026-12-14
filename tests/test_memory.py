import os

from PIL import Image
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockModule,
    mock_integration,
)

from custom_components.llmvision_memory.const import DOMAIN


def _img(path, color):
    Image.new("RGB", (1280, 720), color).save(path, "JPEG")


async def _setup(hass, tmp_path):
    hass.config.config_dir = str(tmp_path)
    mock_integration(hass, MockModule("llmvision"))
    lv = MockConfigEntry(domain="llmvision", data={"provider": "Settings", "memory_paths": [], "memory_strings": []})
    lv.add_to_hass(hass)
    me = MockConfigEntry(domain=DOMAIN, data={})
    me.add_to_hass(hass)
    assert await hass.config_entries.async_setup(me.entry_id)
    await hass.async_block_till_done()
    return lv


async def test_remember_cap_forget(hass, tmp_path):
    lv = await _setup(hass, tmp_path)
    snap = tmp_path / "www" / "snap.jpg"
    snap.parent.mkdir()
    for c in ["red", "green", "blue", "white"]:
        _img(snap, c)
        await hass.services.async_call(DOMAIN, "remember", {"name": "Alex", "image_path": str(snap), "max_per_person": 3}, blocking=True, return_response=True)
        await hass.async_block_till_done()
    assert len(lv.data["memory_paths"]) == 3
    assert lv.data["memory_strings"] == ["This is Alex"] * 3
    assert len(lv.data["memory_images_encoded"]) == 3
    assert all(p.startswith(str(tmp_path / "llmvision_memory")) for p in lv.data["memory_paths"])
    assert len(os.listdir(tmp_path / "llmvision_memory")) == 3

    await hass.services.async_call(DOMAIN, "remember", {"name": "Sam", "image_path": str(snap), "description": "This is Sam, the homeowner"}, blocking=True)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.llm_vision_memory_memory_images")
    assert state.state == "4"
    assert state.attributes["people"] == {"Alex": 3, "Sam": 1}

    lst = await hass.services.async_call(DOMAIN, "list", {}, blocking=True, return_response=True)
    assert lst["people"]["Sam"] == 1

    r = await hass.services.async_call(DOMAIN, "forget", {"name": "alex"}, blocking=True, return_response=True)
    assert len(r["removed"]) == 3
    assert lv.data["memory_strings"] == ["This is Sam, the homeowner"]
    assert len(os.listdir(tmp_path / "llmvision_memory")) == 1


async def test_resync_after_manual_edit(hass, tmp_path):
    lv = await _setup(hass, tmp_path)
    a = tmp_path / "a.jpg"; _img(a, "red")
    b = tmp_path / "b.jpg"; _img(b, "blue")
    # user adds a photo via LLM Vision's own form (no encodings)
    d = dict(lv.data); d["memory_paths"] = [str(a)]; d["memory_strings"] = ["This is A"]
    hass.config_entries.async_update_entry(lv, data=d)
    await hass.async_block_till_done()
    assert len(lv.data["memory_images_encoded"]) == 1
    enc_a = lv.data["memory_images_encoded"][0]
    # user swaps the path for another file, same count
    d = dict(lv.data); d["memory_paths"] = [str(b)]
    hass.config_entries.async_update_entry(lv, data=d)
    await hass.async_block_till_done()
    assert lv.data["memory_images_encoded"][0] != enc_a
    # a missing file is dropped
    d = dict(lv.data); d["memory_paths"] = [str(b), str(tmp_path / "gone.jpg")]; d["memory_strings"] = ["This is B", "x"]
    hass.config_entries.async_update_entry(lv, data=d)
    await hass.async_block_till_done()
    assert lv.data["memory_paths"] == [str(b)]


async def test_rejects_non_image(hass, tmp_path):
    lv = await _setup(hass, tmp_path)
    bad = tmp_path / "bad.jpg"; bad.write_text("nope")
    import pytest
    from homeassistant.exceptions import HomeAssistantError
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "remember", {"name": "X", "image_path": str(bad)}, blocking=True)
    assert lv.data["memory_paths"] == []
    assert os.listdir(tmp_path / "llmvision_memory") == []
