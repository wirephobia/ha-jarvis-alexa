"""Move a device to another area, in two steps: say what would move, then do it."""

from __future__ import annotations

import re
import time

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er

PENDING_SECONDS = 300
MAX_LISTED = 8
FILLER = {"the", "a", "an", "my", "our", "device", "area", "room", "to", "in"}


def words(text: str) -> list[str]:
    """Lower-case words without punctuation or filler."""
    found = re.findall(r"[a-z0-9]+", str(text).lower().replace("'", "").replace("’", ""))
    return [w for w in found if w not in FILLER] or found


def _same(a: str, b: str) -> bool:
    """The same word, or one shortened ("ext" and "extension"). Numbers must be equal."""
    if a == b:
        return True
    if a.isdigit() or b.isdigit():
        return False
    return min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a))


def score(query: list[str], name: list[str]) -> float:
    """2 = same name, 1 = every word asked for is in the name, below 1 = only some."""
    if not query or not name:
        return 0
    if query == name:
        return 2
    return sum(any(_same(q, n) for n in name) for q in query) / len(query)


def find(query: str, options: dict[str, list[str]]) -> tuple[list[str], list[str]]:
    """Return (matches, near misses) as option ids. options = id -> its names."""
    asked = words(query)
    scored = {k: max((score(asked, words(n)) for n in names), default=0) for k, names in options.items()}
    for level in (2, 1):
        hits = [k for k, s in scored.items() if s >= level]
        if hits:
            return hits, []
    near = sorted((k for k, s in scored.items() if s >= 0.5), key=lambda k: -scored[k])
    return [], near[:MAX_LISTED]


class DeviceMover:
    """Keeps the one move that is waiting for a yes."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._pending: dict | None = None

    def _area_name(self, area_id: str | None) -> str:
        area = ar.async_get(self._hass).async_get_area(area_id) if area_id else None
        return area.name if area else "no area"

    def _device_names(self) -> dict[str, list[str]]:
        names: dict[str, list[str]] = {}
        for device in dr.async_get(self._hass).devices.values():
            if device.disabled_by or device.entry_type is not None:
                continue
            names[device.id] = [n for n in (device.name_by_user or device.name,) if n]
        for entity in er.async_get(self._hass).entities.values():
            if entity.device_id not in names or entity.entity_category or entity.disabled_by:
                continue
            state = self._hass.states.get(entity.entity_id)
            if state and state.attributes.get("friendly_name"):
                names[entity.device_id].append(state.attributes["friendly_name"])
        return names

    def handle(self, call: ServiceCall) -> dict:
        if call.data["confirmed"]:
            return self._confirm(call)
        return self._prepare(call)

    def _prepare(self, call: ServiceCall) -> dict:
        self._pending = None
        areas = {
            a.id: [a.name, *(x for x in a.aliases if isinstance(x, str))]
            for a in ar.async_get(self._hass).async_list_areas()
        }
        area_hits, _ = find(call.data["area"], areas)
        if len(area_hits) != 1:
            listed = area_hits or list(areas)
            return {
                "status": "which_area",
                "message": "Nothing has moved. Ask which area is meant.",
                "areas": sorted(self._area_name(a) for a in listed),
            }
        names = self._device_names()
        hits, near = find(call.data["device"], names)
        registry = dr.async_get(self._hass)
        if len(hits) != 1:
            listed = hits or near
            return {
                "status": "which_device" if listed else "not_found",
                "message": "Nothing has moved. "
                + ("Ask which device is meant." if listed else "No device has a name like that."),
                "devices": [
                    {"name": names[d][0] if names[d] else d, "area": self._area_name(registry.async_get(d).area_id)}
                    for d in listed[:MAX_LISTED]
                ],
                "more": max(0, len(listed) - MAX_LISTED),
            }
        device = registry.async_get(hits[0])
        result = {
            "device": device.name_by_user or device.name,
            "from_area": self._area_name(device.area_id),
            "to_area": self._area_name(area_hits[0]),
        }
        if device.area_id == area_hits[0]:
            return {"status": "already_there", "message": "It is already in that area.", **result}
        self._pending = {
            "device_id": device.id,
            "area_id": area_hits[0],
            "user_id": call.context.user_id,
            "request": {call.context.id, call.context.parent_id} - {None},
            "until": time.monotonic() + PENDING_SECONDS,
        }
        return {
            "status": "needs_yes",
            "message": "Nothing has moved yet. Say the device and both areas, and ask for a yes.",
            **result,
        }

    def _confirm(self, call: ServiceCall) -> dict:
        pending = self._pending
        if (
            not pending
            or time.monotonic() > pending["until"]
            or pending["user_id"] != call.context.user_id
        ):
            return {"status": "nothing_waiting", "message": "Nothing has moved. Start again with confirmed off."}
        if pending["request"] & {call.context.id, call.context.parent_id}:
            # The same spoken request can't ask the question and answer it.
            return {"status": "needs_yes", "message": "Nothing has moved. The person has not answered yet: ask, then wait."}
        self._pending = None
        registry = dr.async_get(self._hass)
        device = registry.async_get(pending["device_id"])
        if device is None or ar.async_get(self._hass).async_get_area(pending["area_id"]) is None:
            return {"status": "gone", "message": "Nothing has moved. The device or area no longer exists."}
        before = device.area_id
        registry.async_update_device(device.id, area_id=pending["area_id"])
        moved = registry.async_get(device.id)
        # An item with an area of its own does not follow its device.
        own = [
            {"name": (s.name if (s := self._hass.states.get(e.entity_id)) else e.entity_id),
             "area": self._area_name(e.area_id)}
            for e in er.async_entries_for_device(er.async_get(self._hass), device.id)
            if e.area_id and e.area_id != pending["area_id"]
        ]
        return {
            "status": "moved" if moved.area_id == pending["area_id"] else "failed",
            "device": moved.name_by_user or moved.name,
            "from_area": self._area_name(before),
            "to_area": self._area_name(moved.area_id),
            "stayed_behind": own[:MAX_LISTED],
        }
