"""Which room each Alexa speaker is in, learned as requests arrive."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import STORAGE_KEY, STORAGE_VERSION


class RoomMap:
    """device_id (Alexa's, per skill) -> room name; '' while not yet named."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, str]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.devices: dict[str, str] = {}

    async def async_load(self) -> None:
        self.devices = await self._store.async_load() or {}

    def room(self, device_id: str) -> str:
        return self.devices.get(device_id, "")

    def seen(self, device_id: str) -> None:
        if device_id and device_id not in self.devices:
            self.devices[device_id] = ""
            self._store.async_delay_save(lambda: self.devices, 1)

    def set_room(self, device_id: str, room: str) -> None:
        self.devices[device_id] = room
        self._store.async_delay_save(lambda: self.devices, 1)

    def forget(self, device_id: str) -> None:
        self.devices.pop(device_id, None)
        self._store.async_delay_save(lambda: self.devices, 1)
