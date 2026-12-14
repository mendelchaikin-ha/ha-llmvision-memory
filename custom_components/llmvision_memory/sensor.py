"""Sensor showing how many memory images LLM Vision has, per person."""

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import DOMAIN, SIGNAL_UPDATED


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([MemorySensor(hass, entry)])


class MemorySensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_name = "Memory images"
    _attr_icon = "mdi:face-recognition"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "images"

    def __init__(self, hass, entry):
        self.hass = hass
        self._attr_unique_id = f"{entry.entry_id}_memory_images"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="LLM Vision Memory",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self):
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_UPDATED, self._refresh)
        )
        self._refresh()

    @callback
    def _refresh(self):
        manager = self.hass.data.get(DOMAIN)
        try:
            people = manager.people() if manager else {}
        except Exception:  # noqa: BLE001  (LLM Vision not loaded yet)
            people = {}
        self._attr_native_value = sum(people.values())
        self._attr_extra_state_attributes = {"people": people}
        if self.hass and self.entity_id:
            self.async_write_ha_state()
