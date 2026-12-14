"""LLM Vision Memory Manager.

Adds actions that write people straight into LLM Vision's memory
(the "Settings" entry's memory_paths / memory_strings), so no copy-paste
in the LLM Vision settings form is needed.

LLM Vision reads memory from the Settings entry on every analyzer call,
so changes apply to the next analysis with no reload.
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import os
import shutil
from datetime import datetime

import voluptuous as vol
from PIL import Image

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.util import slugify

from .const import (
    CONF_MEMORY_IMAGES_ENCODED,
    CONF_MEMORY_PATHS,
    CONF_MEMORY_STRINGS,
    DEFAULT_MAX_PER_PERSON,
    DOMAIN,
    ENCODE_MAX_SIDE,
    LLMVISION_DOMAIN,
    MEMORY_DIR,
    SIGNAL_UPDATED,
    STORE_KEY,
    STORE_VERSION,
)

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR]

REMEMBER_SCHEMA = vol.Schema(
    {
        vol.Required("name"): vol.All(cv.string, vol.Length(min=1, max=60)),
        vol.Exclusive("image_path", "source"): cv.string,
        vol.Exclusive("camera_entity", "source"): cv.entity_id,
        vol.Optional("description"): cv.string,
        vol.Optional("max_per_person", default=DEFAULT_MAX_PER_PERSON): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=10)
        ),
    }
)
FORGET_SCHEMA = vol.Schema(
    {
        vol.Required("name"): cv.string,
        vol.Optional("delete_files", default=True): cv.boolean,
    }
)


def _encode(path: str) -> str:
    """Resize to max 512px and base64-encode, like LLM Vision does."""
    with Image.open(path) as img:
        img.load()
        width, height = img.size
        if width >= height:
            size = (ENCODE_MAX_SIDE, max(1, int(ENCODE_MAX_SIDE * height / width)))
        else:
            size = (max(1, int(ENCODE_MAX_SIDE * width / height)), ENCODE_MAX_SIDE)
        img = img.resize(size)
        if img.mode != "RGB":
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
    return base64.b64encode(buf.getvalue()).decode("utf-8")


class MemoryManager:
    """Owns the memory folder, the name index and the LLM Vision entry data."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.folder = hass.config.path(MEMORY_DIR)
        self._store: Store = Store(hass, STORE_VERSION, STORE_KEY)
        self._index: dict[str, dict] = {}  # path -> {name, description, added}
        self._lock = asyncio.Lock()
        self._encoded_for: list[str] = []  # paths the stored encodings match

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self._index = data.get("index", {})
        self._encoded_for = data.get("encoded_for", [])
        await self.hass.async_add_executor_job(os.makedirs, self.folder, 0o755, True)

    async def _save(self) -> None:
        await self._store.async_save(
            {"index": self._index, "encoded_for": self._encoded_for}
        )

    def _settings_entry(self) -> ConfigEntry:
        for entry in self.hass.config_entries.async_entries(LLMVISION_DOMAIN):
            if entry.data.get("provider") == "Settings":
                return entry
        raise HomeAssistantError(
            "LLM Vision Settings entry not found - set up LLM Vision first"
        )

    def people(self) -> dict[str, int]:
        """Count memory images per person (managed + manually added)."""
        entry = self._settings_entry()
        counts: dict[str, int] = {}
        for path, desc in zip(
            entry.data.get(CONF_MEMORY_PATHS) or [],
            entry.data.get(CONF_MEMORY_STRINGS) or [],
        ):
            name = self._index.get(path, {}).get("name") or desc
            counts[name] = counts.get(name, 0) + 1
        return counts

    async def _write_entry(self, paths: list[str], strings: list[str]) -> None:
        """Write lists + pre-encoded images so LLM Vision never re-encodes."""
        encoded = []
        for path in paths:
            encoded.append(await self.hass.async_add_executor_job(_encode, path))
        entry = self._settings_entry()
        data = dict(entry.data)
        data[CONF_MEMORY_PATHS] = paths
        data[CONF_MEMORY_STRINGS] = strings
        data[CONF_MEMORY_IMAGES_ENCODED] = encoded
        data.pop("images", None)  # stray key LLM Vision's _update_memory writes
        self._encoded_for = list(paths)
        self.hass.config_entries.async_update_entry(entry, data=data)
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)

    async def remember(self, call: ServiceCall) -> dict:
        name: str = call.data["name"].strip()
        description = call.data.get("description") or f"This is {name}"
        max_keep: int = call.data["max_per_person"]
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = await self.hass.async_add_executor_job(
            _unique_path, self.folder, f"{slugify(name)}_{stamp}"
        )

        if "camera_entity" in call.data:
            from homeassistant.components.camera import async_get_image

            image = await async_get_image(self.hass, call.data["camera_entity"])
            await self.hass.async_add_executor_job(_write_bytes, dest, image.content)
        elif "image_path" in call.data:
            src = call.data["image_path"]
            in_config = os.path.realpath(src).startswith(self.hass.config.config_dir + os.sep)
            if not (in_config or self.hass.config.is_allowed_path(src)):
                raise ServiceValidationError(f"Path not allowed: {src}")
            if not await self.hass.async_add_executor_job(os.path.isfile, src):
                raise ServiceValidationError(f"Image not found: {src}")
            await self.hass.async_add_executor_job(shutil.copyfile, src, dest)
        else:
            raise ServiceValidationError("Give image_path or camera_entity")

        # Make sure it is a readable image before touching LLM Vision
        try:
            await self.hass.async_add_executor_job(_encode, dest)
        except Exception as err:  # noqa: BLE001
            await self.hass.async_add_executor_job(_safe_remove, dest)
            raise HomeAssistantError(f"Not a usable image: {err}") from err

        async with self._lock:
            entry = self._settings_entry()
            paths = list(entry.data.get(CONF_MEMORY_PATHS) or [])
            strings = list(entry.data.get(CONF_MEMORY_STRINGS) or [])
            paths.append(dest)
            strings.append(description)
            self._index[dest] = {"name": name, "description": description, "added": stamp}

            # keep only the newest N managed images for this person
            mine = [p for p in paths if self._index.get(p, {}).get("name", "").lower() == name.lower()]
            removed = []
            for old in mine[:-max_keep] if len(mine) > max_keep else []:
                i = paths.index(old)
                paths.pop(i)
                strings.pop(i)
                self._index.pop(old, None)
                removed.append(old)
                await self.hass.async_add_executor_job(_safe_remove, old)

            await self._write_entry(paths, strings)
            await self._save()

        _LOGGER.info("Remembered %s (%s); dropped %d old image(s)", name, dest, len(removed))
        return {
            "name": name,
            "path": dest,
            "description": description,
            "images_for_person": min(len(mine), max_keep),
            "removed": removed,
            "total_images": len(paths),
        }

    async def forget(self, call: ServiceCall) -> dict:
        name = call.data["name"].strip().lower()
        async with self._lock:
            entry = self._settings_entry()
            paths = list(entry.data.get(CONF_MEMORY_PATHS) or [])
            strings = list(entry.data.get(CONF_MEMORY_STRINGS) or [])
            keep_p, keep_s, removed = [], [], []
            for p, s in zip(paths, strings):
                who = self._index.get(p, {}).get("name", "")
                if who.lower() == name or s.strip().lower() in (name, f"this is {name}"):
                    removed.append(p)
                    self._index.pop(p, None)
                    if call.data["delete_files"] and p.startswith(self.folder):
                        await self.hass.async_add_executor_job(_safe_remove, p)
                else:
                    keep_p.append(p)
                    keep_s.append(s)
            if removed:
                await self._write_entry(keep_p, keep_s)
                await self._save()
        return {"removed": removed, "total_images": len(keep_p)}

    async def async_resync(self) -> None:
        """Re-encode when memory was edited in LLM Vision's own settings form.

        LLM Vision keeps the old encodings when its form changes the paths, and
        only re-encodes (on every request, without saving) when the counts differ.
        A path swapped for another one would keep showing the old photo.
        """
        async with self._lock:
            try:
                entry = self._settings_entry()
            except HomeAssistantError:
                return
            paths = list(entry.data.get(CONF_MEMORY_PATHS) or [])
            strings = list(entry.data.get(CONF_MEMORY_STRINGS) or [])
            encoded = entry.data.get(CONF_MEMORY_IMAGES_ENCODED) or []
            if paths == self._encoded_for and len(encoded) == len(paths):
                return
            exists = await self.hass.async_add_executor_job(
                lambda: [os.path.isfile(p) for p in paths]
            )
            keep = [(p, s) for (p, s), ok in zip(zip(paths, strings), exists) if ok]
            for p, ok in zip(paths, exists):
                if not ok:
                    _LOGGER.warning("Memory image missing, dropping it: %s", p)
                    self._index.pop(p, None)
            await self._write_entry([p for p, _ in keep], [s for _, s in keep])
            await self._save()
            _LOGGER.info("Re-synced LLM Vision memory (%d images)", len(keep))

    async def list_memory(self, call: ServiceCall) -> dict:
        entry = self._settings_entry()
        items = [
            {
                "path": p,
                "description": s,
                "name": self._index.get(p, {}).get("name"),
                "managed": p in self._index,
            }
            for p, s in zip(
                entry.data.get(CONF_MEMORY_PATHS) or [],
                entry.data.get(CONF_MEMORY_STRINGS) or [],
            )
        ]
        return {"people": self.people(), "items": items}


def _unique_path(folder: str, base: str) -> str:
    """Return folder/base.jpg, or base_2.jpg, base_3.jpg... if taken."""
    path = os.path.join(folder, f"{base}.jpg")
    n = 2
    while os.path.exists(path):
        path = os.path.join(folder, f"{base}_{n}.jpg")
        n += 1
    return path


def _write_bytes(path: str, content: bytes) -> None:
    with open(path, "wb") as f:
        f.write(content)


def _safe_remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    manager = MemoryManager(hass)
    await manager.async_load()
    hass.data[DOMAIN] = manager

    async def _remember(call: ServiceCall) -> ServiceResponse:
        return await manager.remember(call)

    async def _forget(call: ServiceCall) -> ServiceResponse:
        return await manager.forget(call)

    async def _list(call: ServiceCall) -> ServiceResponse:
        return await manager.list_memory(call)

    hass.services.async_register(
        DOMAIN, "remember", _remember, REMEMBER_SCHEMA, SupportsResponse.OPTIONAL
    )
    hass.services.async_register(
        DOMAIN, "forget", _forget, FORGET_SCHEMA, SupportsResponse.OPTIONAL
    )
    hass.services.async_register(
        DOMAIN, "list", _list, vol.Schema({}), SupportsResponse.ONLY
    )

    async def _llmvision_changed(_hass, _entry) -> None:
        await manager.async_resync()

    try:
        settings = manager._settings_entry()
        entry.async_on_unload(settings.add_update_listener(_llmvision_changed))
    except HomeAssistantError:
        _LOGGER.warning("LLM Vision Settings entry not found yet")
    if hass.is_running:
        hass.async_create_task(manager.async_resync())
    else:

        async def _on_started(_event) -> None:
            await manager.async_resync()

        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _on_started)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    for svc in ("remember", "forget", "list"):
        hass.services.async_remove(DOMAIN, svc)
    hass.data.pop(DOMAIN, None)
    return ok
