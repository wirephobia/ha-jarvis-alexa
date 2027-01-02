"""Jarvis for Alexa: an Alexa custom skill endpoint that hands speech to Jarvis."""

from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import (
    API_BASE,
    CONF_AGENT_ID,
    CONF_PATH_TOKEN,
    CONF_SKILL_ID,
    CONF_VOICE,
    DEFAULT_AGENT_ID,
    DEFAULT_VOICE,
    DOMAIN,
)
from .cinema import async_refresh, async_sessions
from .move import DeviceMover
from .rooms import PeopleMap, RoomMap
from .verify import AlexaVerifier
from .view import CertificateView, JarvisAlexaView, WrongPathView

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR]

SET_ROOM_SCHEMA = vol.Schema(
    {vol.Required("device_id"): cv.string, vol.Required("room"): cv.string}
)
FORGET_SCHEMA = vol.Schema({vol.Required("device_id"): cv.string})
SET_PERSON_SCHEMA = vol.Schema(
    {vol.Required("person_id"): cv.string, vol.Required("name"): cv.string}
)
FORGET_PERSON_SCHEMA = vol.Schema({vol.Required("person_id"): cv.string})


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    rooms = RoomMap(hass)
    await rooms.async_load()
    people = PeopleMap(hass)
    await people.async_load()
    data = {**entry.data, **entry.options}
    verifier = AlexaVerifier(hass, data[CONF_SKILL_ID])
    view = JarvisAlexaView(
        hass,
        data[CONF_PATH_TOKEN],
        verifier,
        rooms,
        people,
        data.get(CONF_AGENT_ID) or DEFAULT_AGENT_ID,
        data.get(CONF_VOICE, DEFAULT_VOICE),
    )
    store = hass.data.setdefault(DOMAIN, {})
    registered: JarvisAlexaView | None = store.get("view")
    if registered is None or registered.url != view.url:
        hass.http.register_view(view)
        hass.http.register_view(CertificateView(data[CONF_PATH_TOKEN]))
        store["view"] = view
        if not store.get("wrong_path"):
            hass.http.register_view(WrongPathView())
            store["wrong_path"] = True
    else:
        # HTTP views can't be removed; point the live one at the new settings.
        registered.__dict__.update(
            {k: v for k, v in view.__dict__.items() if k.startswith("_")}
        )
    store[entry.entry_id] = {"rooms": rooms, "people": people}

    async def set_room(call: ServiceCall) -> None:
        rooms.set_room(call.data["device_id"], call.data["room"])

    async def forget(call: ServiceCall) -> None:
        rooms.forget(call.data["device_id"])

    hass.services.async_register(DOMAIN, "set_room", set_room, SET_ROOM_SCHEMA)
    hass.services.async_register(DOMAIN, "forget_speaker", forget, FORGET_SCHEMA)

    async def set_person(call: ServiceCall) -> None:
        people.set_room(call.data["person_id"], call.data["name"])

    async def forget_person(call: ServiceCall) -> None:
        people.forget(call.data["person_id"])

    hass.services.async_register(DOMAIN, "set_person", set_person, SET_PERSON_SCHEMA)
    hass.services.async_register(DOMAIN, "forget_person", forget_person, FORGET_PERSON_SCHEMA)

    async def cinema_sessions(call: ServiceCall) -> ServiceResponse:
        return await async_sessions(
            hass, call.data.get("cinema", "victoria point"), call.data.get("day"), call.data.get("film")
        )

    hass.services.async_register(
        DOMAIN, "cinema_sessions", cinema_sessions,
        vol.Schema({
            vol.Optional("cinema", default="victoria point"): cv.string,
            vol.Optional("day"): cv.string,
            vol.Optional("film"): cv.string,
        }),
        supports_response=SupportsResponse.ONLY,
    )

    mover = DeviceMover(hass)

    async def move_device(call: ServiceCall) -> ServiceResponse:
        return mover.handle(call)

    hass.services.async_register(
        DOMAIN, "move_device", move_device,
        vol.Schema({
            vol.Optional("device", default=""): cv.string,
            vol.Optional("area", default=""): cv.string,
            vol.Optional("confirmed", default=False): cv.boolean,
        }),
        supports_response=SupportsResponse.ONLY,
    )

    # Keep the cinema sessions fresh in the background, so answers are instant.
    from datetime import timedelta

    from homeassistant.helpers.event import async_call_later, async_track_time_interval

    async def _refresh_cinema(_now=None) -> None:
        try:
            await async_refresh(hass)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Cinema refresh failed: %s", err)

    entry.async_on_unload(async_track_time_interval(hass, _refresh_cinema, timedelta(hours=1)))
    entry.async_on_unload(async_call_later(hass, 60, _refresh_cinema))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if not entry.data.get("announced"):
        try:
            base = get_url(hass, allow_internal=False, prefer_cloud=True)
        except NoURLAvailableError:
            base = "https://<your Home Assistant Cloud address>"
        persistent_notification.async_create(
            hass,
            "Paste this into the Alexa developer console, under **Endpoint → HTTPS → "
            f"Default Region**:\n\n`{base}{API_BASE}/{data[CONF_PATH_TOKEN]}`\n\n"
            "For the certificate, choose \"My development endpoint has a certificate "
            "from a trusted certificate authority\".",
            title="Jarvis for Alexa: skill endpoint",
            notification_id="jarvis_alexa_endpoint",
        )
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "announced": True}
        )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        hass.services.async_remove(DOMAIN, "set_room")
        hass.services.async_remove(DOMAIN, "forget_speaker")
        hass.services.async_remove(DOMAIN, "set_person")
        hass.services.async_remove(DOMAIN, "forget_person")
        hass.services.async_remove(DOMAIN, "move_device")
    return ok
