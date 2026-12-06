"""Configure TLS and separate bridge/speech credentials; speech is optional."""
import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, OptionsFlow
from homeassistant.helpers import selector
from . import DOMAIN
from .client import tls_context

FIELDS = ("core_url", "core_key", "core_ca_file", "speech_url", "speech_key", "speech_ca_file", "streaming_enabled")
SCHEMA = vol.Schema({
    vol.Required("core_url", description={"suggested_value": "https://bridge.example.test:8444"}): str,
    vol.Required("core_key"): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
    vol.Optional("core_ca_file", default=""): str,
    vol.Optional("speech_url", default=""): str,
    vol.Optional("speech_key", default=""): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
    vol.Optional("speech_ca_file", default=""): str,
    vol.Optional("streaming_enabled", default=False): bool,
})


class JevConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    def async_get_options_flow(config_entry):
        return JevOptionsFlow()

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                user_input = {**user_input, "speech_url": user_input.get("speech_url", "").strip()}
                if not user_input["speech_url"]:
                    # Conversation agent only; STT/TTS come from other providers.
                    user_input.update(speech_key="", speech_ca_file="", streaming_enabled=False)
                for prefix in ("core", "speech") if user_input["speech_url"] else ("core",):
                    await self.hass.async_add_executor_job(tls_context, user_input[prefix + "_url"], user_input.get(prefix + "_ca_file", ""))
                    if len(user_input[prefix + "_key"]) < 32:
                        raise ValueError("Key too short")
            except (ValueError, OSError):
                errors["base"] = "invalid_config"
            else:
                return self.async_create_entry(title="House Intent", data=user_input)
        return self.async_show_form(step_id="user", data_schema=SCHEMA, errors=errors)


class JevOptionsFlow(OptionsFlow):
    """Enable streaming for an existing entry without touching its credentials."""

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data={
                "streaming_enabled": user_input.get("streaming_enabled") is True})
        enabled = self.config_entry.options.get("streaming_enabled",
            self.config_entry.data.get("streaming_enabled", False)) is True
        return self.async_show_form(step_id="init", data_schema=vol.Schema({
            vol.Required("streaming_enabled", default=enabled): bool}))
