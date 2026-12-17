"""Config flow: the skill ID from the Alexa developer console, the agent, the voice."""

from __future__ import annotations

import secrets
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers import selector

from .const import (
    CONF_AGENT_ID,
    CONF_PATH_TOKEN,
    CONF_SKILL_ID,
    CONF_VOICE,
    DEFAULT_AGENT_ID,
    DEFAULT_VOICE,
    DOMAIN,
)


class JarvisAlexaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up the skill endpoint."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            skill_id = user_input[CONF_SKILL_ID].strip()
            if not skill_id.startswith("amzn1.ask.skill."):
                errors[CONF_SKILL_ID] = "bad_skill_id"
            else:
                await self.async_set_unique_id(skill_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="Jarvis for Alexa",
                    data={
                        CONF_SKILL_ID: skill_id,
                        CONF_AGENT_ID: user_input[CONF_AGENT_ID],
                        CONF_VOICE: user_input.get(CONF_VOICE, "").strip(),
                        CONF_PATH_TOKEN: secrets.token_urlsafe(24),
                    },
                )
        schema = vol.Schema(
            {
                vol.Required(CONF_SKILL_ID): str,
                vol.Required(CONF_AGENT_ID, default=DEFAULT_AGENT_ID): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="conversation")
                ),
                vol.Optional(CONF_VOICE, default=DEFAULT_VOICE): str,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)
