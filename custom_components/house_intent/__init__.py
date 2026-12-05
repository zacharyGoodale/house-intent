"""HA platform adapters for the remote Jev core and Mac mini speech service."""
from homeassistant.const import Platform
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from .client import VoiceClient, ServiceError, streaming_supported

DOMAIN = "house_intent"
PLATFORMS = [Platform.CONVERSATION, Platform.STT, Platform.TTS]


async def async_setup(hass, config):
    from .schedules import async_setup as setup_schedules
    await setup_schedules(hass)
    return True


async def async_setup_entry(hass, entry):
    from .session import async_register
    async_register(hass)
    session = async_get_clientsession(hass)
    data = entry.data
    try:
        core = await hass.async_add_executor_job(VoiceClient, session, data["core_url"], data["core_key"], data.get("core_ca_file", ""))
        speech = await hass.async_add_executor_job(VoiceClient, session, data["speech_url"], data["speech_key"], data.get("speech_ca_file", ""))
        core_models = await core.request("/v1/models")
        models = await speech.request("/v1/models")
        if not {"stt", "tts"}.issubset({m["id"] for m in models["data"]}):
            raise ValueError("Missing speech models")
    except (ServiceError, ValueError, OSError, KeyError, TypeError) as err:
        raise ConfigEntryNotReady("Core or speech service unavailable; check TLS, keys and URLs") from err
    # Native Assist overlap needs both halves. Capability mismatch retains v1.
    streaming = streaming_supported(core_models, models,
        entry.options.get("streaming_enabled", data.get("streaming_enabled")))
    core.supports_streaming = speech.supports_streaming = streaming
    entry.runtime_data = {"core": core, "speech": speech, "streaming_enabled": streaming,
                          "session_supported": core_models.get("session_contract_version") == 1}
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(async_update_options))
    return True


async def async_update_options(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
