"""A sensor showing the last thing asked through Alexa, and the speakers seen."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SIGNAL_REQUEST


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([LastRequestSensor(hass, entry)])


class LastRequestSensor(SensorEntity):
    """State = when; attributes = what was asked, the answer, the room, the speakers."""

    _attr_has_entity_name = True
    _attr_name = "Last request"
    _attr_icon = "mdi:account-voice"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_should_poll = False

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_last_request"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, entry.entry_id)},
            "name": "Jarvis for Alexa",
            "entry_type": "service",
        }
        self._last: dict[str, Any] = {}

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_REQUEST, self._update)
        )

    @callback
    def _update(self, data: dict[str, Any]) -> None:
        self._last = data
        self._attr_native_value = dt_util.parse_datetime(data["time"])
        self.async_write_ha_state()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        rooms = self.hass.data[DOMAIN][self._entry.entry_id]["rooms"].devices
        return {
            "text": self._last.get("text"),
            "answer": self._last.get("answer"),
            "room": self._last.get("room"),
            "device_id": self._last.get("device_id"),
            "late": self._last.get("late"),
            "person": self._last.get("person"),
            "person_id": self._last.get("person_id"),
            "speakers": rooms,
            "people": self.hass.data[DOMAIN][self._entry.entry_id]["people"].devices,
        }
