"""The skill endpoint: Alexa posts here, Jarvis answers."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import ssl
from html import escape
from typing import Any

import aiohttp
from aiohttp import web
from homeassistant.components import conversation
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import intent
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .const import (
    ANSWER_DEADLINE,
    API_BASE,
    EVENT_LATE_ANSWER,
    EVENT_REQUEST,
    MAX_SPEECH_CHARS,
    PROGRESSIVE_AFTER,
    REPLY_SCRIPT,
    REPLY_SCRIPT_TIMEOUT,
    SIGNAL_REQUEST,
)
from .phrases import HOLDING_CLIPS, NOT_CAUGHT_CLIP, STILL_WORKING_CLIP, Clip, question_clip
from .rooms import PeopleMap, RoomMap
from .verify import AlexaVerifier, VerificationError

_LOGGER = logging.getLogger(__name__)

ASK_INTENT = "AskJarvisIntent"
QUERY_SLOT = "query"


def _clean(text: str) -> str:
    """Make an agent reply fit for speaking: no markdown, no stray symbols."""
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)  # links -> their words
    text = re.sub(r"[*_`#>]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > MAX_SPEECH_CHARS:
        text = text[:MAX_SPEECH_CHARS].rsplit(". ", 1)[0] + "."
    return text


class JarvisAlexaView(HomeAssistantView):
    """Receives Alexa requests on /api/jarvis_alexa/<token>."""

    requires_auth = False  # Amazon signs its requests; we check that instead
    cors_allowed = False

    def __init__(
        self,
        hass: HomeAssistant,
        token: str,
        verifier: AlexaVerifier,
        rooms: RoomMap,
        people: PeopleMap,
        agent_id: str,
        voice: str,
    ) -> None:
        self.url = f"{API_BASE}/{token}"
        self.name = "api:jarvis_alexa"
        self._hass = hass
        self._verifier = verifier
        self._rooms = rooms
        self._people = people
        self._agent_id = agent_id
        self._voice = voice
        self._last_clip: Clip | None = None

    # ---------- replies ----------

    def _ssml(self, text: str) -> str:
        body = escape(text, quote=False)
        if self._voice:
            body = f'<voice name="{escape(self._voice)}">{body}</voice>'
        return f"<speak>{body}</speak>"

    def _reply(
        self,
        text: str,
        end: bool,
        attributes: dict[str, Any] | None = None,
        reprompt: str | None = None,
        ssml: str | None = None,
        reprompt_ssml: str | None = None,
    ) -> web.Response:
        response: dict[str, Any] = {
            "outputSpeech": {"type": "SSML", "ssml": ssml or self._ssml(text)},
            "shouldEndSession": end,
        }
        if not end:
            response["reprompt"] = {
                "outputSpeech": {"type": "SSML", "ssml": reprompt_ssml or self._ssml(reprompt or "Anything else?")}
            }
        return web.json_response(
            {"version": "1.0", "sessionAttributes": attributes or {}, "response": response}
        )

    @staticmethod
    def _empty() -> web.Response:
        return web.json_response({"version": "1.0", "response": {}})

    @staticmethod
    def _silent() -> web.Response:
        """End the session without a word: the answer plays on the room's speaker."""
        return web.json_response({"version": "1.0", "response": {"shouldEndSession": True}})

    async def _played_on_speaker(
        self, device_id: str, room: str, text: str, answer: str, needs_reply: bool
    ) -> bool:
        """Offer the answer to the Home Assistant script; True when it plays it."""
        if not self._hass.services.has_service("script", REPLY_SCRIPT):
            return False
        try:
            async with asyncio.timeout(REPLY_SCRIPT_TIMEOUT):
                result = await self._hass.services.async_call(
                    "script",
                    REPLY_SCRIPT,
                    {
                        "device_id": device_id,
                        "room": room,
                        "text": text,
                        "answer": answer,
                        "needs_reply": needs_reply,
                    },
                    blocking=True,
                    return_response=True,
                )
        except Exception as err:  # noqa: BLE001 - Alexa speaks the answer instead
            _LOGGER.warning("The %s script failed, Alexa answers instead: %r", REPLY_SCRIPT, err)
            return False
        return isinstance(result, dict) and result.get("handled") is True

    def _next_clip(self) -> Clip:
        """A random waiting phrase, never the same one twice running."""
        clip = random.choice([c for c in HOLDING_CLIPS if c != self._last_clip])
        self._last_clip = clip
        return clip

    async def _progressive(self, payload: dict[str, Any], ssml: str) -> None:
        """Tell the person we're working on it (Alexa's progressive response)."""
        system = (payload.get("context") or {}).get("System") or {}
        endpoint = system.get("apiEndpoint")
        token = system.get("apiAccessToken")
        request_id = (payload.get("request") or {}).get("requestId")
        if not (endpoint and token and request_id):
            return
        try:
            session = async_get_clientsession(self._hass)
            async with session.post(
                f"{endpoint}/v1/directives",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "header": {"requestId": request_id},
                    "directive": {"type": "VoicePlayer.Speak", "speech": ssml},
                },
                timeout=aiohttp.ClientTimeout(total=2),
            ) as resp:
                if resp.status >= 300:
                    _LOGGER.debug("Progressive response refused: %s", resp.status)
        except Exception as err:  # noqa: BLE001 - a missed "one moment" is harmless
            _LOGGER.debug("Progressive response failed: %s", err)

    # ---------- the conversation ----------

    @staticmethod
    def _instructions(room: str, person: str) -> str:
        """Extra system prompt for one Alexa session: who is speaking, and where."""
        where = (
            f"the {room}" if room else "a room that isn't known yet"
        )
        return (
            f"This request was spoken to an Alexa speaker in {where} and your reply "
            "will be read aloud there by Alexa. 'Here' or 'this room' means that room. "
            + (
                f"When a request about lights, fans, blinds, air con, media or other devices "
                f"names no room, it means the {room}: act on the {room} without asking "
                f"which area. "
                if room else ""
            )
            + (
                f"Alexa recognised the voice: the person speaking is {person}. 'I', 'me' "
                f"and 'my' mean {person}, and 'you' in your reply is {person}. "
                if person else
                "Alexa didn't recognise who is speaking. "
            )
            + "Reply in short plain spoken sentences, with no lists or formatting."
        )

    async def _converse(
        self, text: str, conversation_id: str | None, room: str, extra: str, note: str = ""
    ) -> conversation.ConversationResult:
        # Room-less device commands ("turn on the lights") get the speaker's room,
        # so Home Assistant's own sentences can handle them like an area satellite.
        if room and _ROOMLESS_COMMAND.match(text) and not _NAMES_A_PLACE.search(text):
            text = f"{text} in the {room}"
        # Like the Voice PE pipeline's "prefer local": Home Assistant's own sentences
        # (and our conversation-trigger automations) answer first; Claude otherwise.
        local = await conversation.async_converse(
            hass=self._hass, text=text, conversation_id=None, context=Context(),
            language="en", agent_id="conversation.home_assistant",
        )
        if local.response.response_type != intent.IntentResponseType.ERROR:
            _LOGGER.debug("Answered locally: %r", text)
            local.conversation_id = conversation_id or local.conversation_id
            return local
        kwargs: dict[str, Any] = {
            "hass": self._hass,
            "text": f"{note}{text}",
            "conversation_id": conversation_id,
            "context": Context(),
            "language": "en",
            "agent_id": self._agent_id,
        }
        try:
            return await conversation.async_converse(**kwargs, extra_system_prompt=extra)
        except TypeError:
            return await conversation.async_converse(**kwargs)

    async def _answer(
        self, payload: dict[str, Any], text: str, attrs: dict[str, Any], device_id: str,
        person_id: str = "",
    ) -> web.Response:
        room = self._rooms.room(device_id)
        person = self._people.name(person_id) if person_id else ""
        # Claude refuses a follow-up whose system prompt differs from the one the
        # conversation started with, and Alexa often recognises the voice in one turn
        # but not the next. So the instructions are fixed for the whole session, and a
        # newly recognised voice is mentioned in the message instead.
        note = ""
        if "instructions" not in attrs:
            attrs = {**attrs, "instructions": self._instructions(room, person), "person": person}
        elif person and person != attrs.get("person"):
            note = f"(The person speaking now is {person}.) "
            attrs = {**attrs, "person": person}
        started = dt_util.utcnow()
        self._hass.bus.async_fire(
            EVENT_REQUEST,
            {"device_id": device_id, "room": room, "text": text, "person": person},
        )
        task = self._hass.async_create_task(
            self._converse(text, attrs.get("conversation_id"), room, attrs["instructions"], note),
            "jarvis_alexa converse",
        )

        clip_ends = 0.0  # seconds after the start of this request
        done, _ = await asyncio.wait({task}, timeout=PROGRESSIVE_AFTER)
        if not done:
            clip = self._next_clip()
            await self._progressive(payload, clip.ssml)
            clip_ends = (dt_util.utcnow() - started).total_seconds() + clip.seconds
            remaining = ANSWER_DEADLINE - (dt_util.utcnow() - started).total_seconds()
            done, _ = await asyncio.wait({task}, timeout=max(remaining, 0.1))

        if not done:
            def _late(fut: asyncio.Task) -> None:
                if fut.cancelled() or fut.exception():
                    return
                speech = _clean(fut.result().response.speech.get("plain", {}).get("speech", ""))
                self._hass.bus.async_fire(
                    EVENT_LATE_ANSWER,
                    {"device_id": device_id, "room": room, "text": text, "answer": speech,
                     "person": person},
                )
                self._record(device_id, room, text, speech, late=True, person_id=person_id)

            task.add_done_callback(_late)
            self._record(device_id, room, text, "(still working)", person_id=person_id)
            return self._reply(
                STILL_WORKING_CLIP.words, end=True, ssml=STILL_WORKING_CLIP.ssml,
            )

        try:
            result = task.result()
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Jarvis failed to answer %r", text)
            return self._reply("Sorry, something went wrong. Please try again.", end=True)

        speech = _clean(result.response.speech.get("plain", {}).get("speech", "")) or "Done."
        attrs = {**attrs, "conversation_id": result.conversation_id}
        keep_open = bool(attrs.get("open")) or bool(
            getattr(result, "continue_conversation", False)
        )
        # Alexa must speak anything that needs an answer, or nobody would be listening.
        needs_reply = keep_open or speech.endswith("?")
        if not needs_reply:
            # A Sonos refuses the answer while Alexa is still talking on it, so let the
            # waiting phrase finish first (within the time Alexa allows us).
            elapsed = (dt_util.utcnow() - started).total_seconds()
            await asyncio.sleep(max(min(clip_ends, ANSWER_DEADLINE) - elapsed, 0))
        played = await self._played_on_speaker(device_id, room, text, speech, needs_reply)
        self._record(device_id, room, text, speech, person_id=person_id)
        if played:
            return self._silent()
        # A question we have a recording of is asked in Jarvis's own voice, and again
        # if nobody answers.
        clip = question_clip(speech)
        ssml = clip.ssml if clip else None
        return self._reply(
            speech, end=not keep_open, attributes=attrs, ssml=ssml, reprompt_ssml=ssml,
        )

    def _record(
        self, device_id: str, room: str, text: str, answer: str, late: bool = False,
        person_id: str = "",
    ) -> None:
        async_dispatcher_send(
            self._hass,
            SIGNAL_REQUEST,
            {
                "device_id": device_id,
                "room": room,
                "text": text,
                "answer": answer,
                "late": late,
                "person_id": person_id,
                "person": self._people.name(person_id) if person_id else "",
                "time": dt_util.utcnow().isoformat(),
            },
        )

    # ---------- entry point ----------

    async def get(self, request: web.Request) -> web.Response:
        """Opening the endpoint in a browser confirms the address is right."""
        return web.Response(text="Jarvis for Alexa is listening. Alexa sends its requests here.")

    async def post(self, request: web.Request) -> web.Response:
        _LOGGER.debug("Alexa request arrived from %s", request.remote)
        try:
            resp = await self._handle(request)
            _LOGGER.debug("Answered the Alexa request with HTTP %s", resp.status)
            return resp
        except Exception:  # noqa: BLE001 - always log, never hang Alexa
            _LOGGER.exception("Failed to handle an Alexa request")
            return self._reply("Sorry, something went wrong in Home Assistant.", end=True)

    async def _handle(self, request: web.Request) -> web.Response:
        body = await request.read()
        try:
            payload = json.loads(body)
        except ValueError:
            return web.Response(status=400)
        try:
            await self._verifier.verify(request.headers, body, payload)
        except VerificationError as err:
            _LOGGER.warning("Rejected an Alexa request: %s", err)
            return web.Response(status=400)

        req = payload.get("request") or {}
        kind = req.get("type")
        session = payload.get("session") or {}
        attrs: dict[str, Any] = dict(session.get("attributes") or {})
        device_id = (
            ((payload.get("context") or {}).get("System") or {}).get("device") or {}
        ).get("deviceId", "")
        self._rooms.seen(device_id)
        # Voice ID: only sent when Skill Personalization is on and the voice is known.
        person_id = (
            ((payload.get("context") or {}).get("System") or {}).get("person") or {}
        ).get("personId", "")
        self._people.seen(person_id)

        if kind == "LaunchRequest":
            attrs["open"] = True
            return self._reply(
                "Jarvis here. What can I do for you?", end=False, attributes=attrs,
                reprompt="What can I do for you?",
            )
        if kind == "SessionEndedRequest":
            reason = req.get("reason") or "ended"
            err = (req.get("error") or {}).get("message")
            self._record(device_id, self._rooms.room(device_id), f"(session {reason.lower()})", err or "")
            return self._empty()
        if kind != "IntentRequest":
            return self._empty()

        intent = req.get("intent") or {}
        name = intent.get("name")
        if name in ("AMAZON.StopIntent", "AMAZON.CancelIntent", "AMAZON.NoIntent"):
            self._record(device_id, self._rooms.room(device_id), f"({name.split('.')[-1]})", "Goodbye.")
            return self._reply("Goodbye.", end=True)
        if name == "AMAZON.HelpIntent":
            attrs["open"] = True
            return self._reply(
                "Ask me anything you'd ask Jarvis, like what's playing in the kitchen, "
                "or turn off the office lights. What would you like?",
                end=False, attributes=attrs,
            )
        if name == ASK_INTENT:
            text = (((intent.get("slots") or {}).get(QUERY_SLOT) or {}).get("value") or "").strip()
            text = re.sub(
                r"^(alexa\s+)?(?:(?:open|ask|tell|start|launch)\s+(?:my\s+)?jarvis|my\s+jarvis)\b[\s,]*(to\s+|about\s+)?",
                "", text, flags=re.IGNORECASE,
            ).strip()
            # Alexa hears the name "Jase" as "Jas", "Jays" or "Jace".
            text = re.sub(r"\b(jas|jays|jace|jaze)\b", "Jase", text, flags=re.IGNORECASE)
            text = re.sub(r"\b(becks|becky|bec|becs)\b", "Bex", text, flags=re.IGNORECASE)
            if _QUIT.match(text):
                self._record(device_id, self._rooms.room(device_id), text, "Goodbye.")
                return self._reply("Goodbye.", end=True)
            if not text and attrs.get("conversation_id"):
                # Jarvis asked something and Alexa didn't turn the answer into words
                # (short answers like "me" can come through empty): ask again.
                self._record(device_id, self._rooms.room(device_id), "(answer not caught)", "Sorry, I didn't catch that.", person_id=person_id)
                return self._reply(
                    NOT_CAUGHT_CLIP.words, end=False, attributes=attrs,
                    ssml=NOT_CAUGHT_CLIP.ssml, reprompt_ssml=NOT_CAUGHT_CLIP.ssml,
                )
            if not text:
                attrs["open"] = True
                return self._reply(
                    "Jarvis here. What can I do for you?", end=False, attributes=attrs,
                    reprompt="What can I do for you?",
                )
            return await self._answer(payload, text, attrs, device_id, person_id)

        return self._reply("Sorry, I can't do that one.", end=True)


class WrongPathView(HomeAssistantView):
    """Logs requests to /api/jarvis_alexa/<anything else>, to spot a wrong address."""

    url = f"{API_BASE}/{{rest}}"
    name = "api:jarvis_alexa:wrong_path"
    requires_auth = False

    async def post(self, request: web.Request, rest: str) -> web.Response:
        _LOGGER.warning(
            "Alexa request to a wrong address (code %s...%s, %d characters)",
            rest[:3], rest[-3:], len(rest),
        )
        return web.Response(status=404)


_QUIT = re.compile(
    r"^(alexa\s+)?(stop|exit|quit|cancel|end|finish|bye|goodbye|good\s*bye|"
    r"no( thanks| thank you)?|nothing( else)?|that'?s (all|it)|that is (all|it)|"
    r"i'?m (done|finished)|thanks?( you)?( jarvis)?|never ?mind)[\s.!]*$",
    re.IGNORECASE,
)
_ROOMLESS_COMMAND = re.compile(
    r"^(please\s+)?(turn|switch|put)\s+(on|off)\s+(the\s+|all\s+(the\s+)?)?"
    r"(lights?|lamps?|fans?|air\s*con|aircon)\s*$|^(open|close)\s+the\s+(blinds?|curtains?)\s*$",
    re.IGNORECASE,
)
_NAMES_A_PLACE = re.compile(r"\b(in|on|at)\s+the\b|\b(room|upstairs|downstairs)\b", re.IGNORECASE)


class CertificateView(HomeAssistantView):
    """GET <endpoint>/certificate.pem: the Home Assistant Cloud certificate to upload to Alexa."""

    requires_auth = False

    def __init__(self, token: str) -> None:
        self.url = f"{API_BASE}/{token}/certificate.pem"
        self.name = "api:jarvis_alexa:certificate"

    async def get(self, request: web.Request) -> web.Response:
        hass = request.app[KEY_HASS]
        from urllib.parse import urlparse

        from homeassistant.helpers.network import get_url

        host = urlparse(get_url(hass, allow_internal=False, prefer_cloud=True)).hostname
        pem = await hass.async_add_executor_job(ssl.get_server_certificate, (host, 443))
        return web.Response(
            text=pem,
            content_type="application/x-pem-file",
            headers={"Content-Disposition": 'attachment; filename="ha-cloud-certificate.pem"'},
        )
