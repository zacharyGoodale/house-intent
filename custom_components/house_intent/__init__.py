"""HA platform adapters for the House Intent bridge and its optional speech service."""
from homeassistant.const import Platform
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from .client import VoiceClient, ServiceError, eou_supported, streaming_supported

DOMAIN = "house_intent"
PLATFORMS = [Platform.CONVERSATION, Platform.STT, Platform.TTS]


def entry_platforms(entry):
    """Without a speech service the entry is only a conversation agent.

    The Assist pipeline can then use any other speech-to-text and text-to-speech
    provider, such as Home Assistant Cloud, Wyoming, or a cloud integration.
    """
    return PLATFORMS if entry.data.get("speech_url") else [Platform.CONVERSATION]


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
        core_models = await core.request("/v1/models")
    except (ServiceError, ValueError, OSError, KeyError, TypeError) as err:
        raise ConfigEntryNotReady("House Intent bridge unavailable; check TLS, key and URL") from err
    speech = models = None
    if data.get("speech_url"):
        try:
            speech = await hass.async_add_executor_job(VoiceClient, session, data["speech_url"], data["speech_key"], data.get("speech_ca_file", ""))
            models = await speech.request("/v1/models")
            if not {"stt", "tts"}.issubset({m["id"] for m in models["data"]}):
                raise ValueError("Missing speech models")
        except (ServiceError, ValueError, OSError, KeyError, TypeError) as err:
            raise ConfigEntryNotReady("Speech service unavailable; check TLS, key and URL") from err
    # Native Assist overlap needs both halves. Capability mismatch retains v1.
    streaming = speech is not None and streaming_supported(core_models, models,
        entry.options.get("streaming_enabled", data.get("streaming_enabled")))
    core.supports_streaming = streaming
    if speech is not None:
        speech.supports_streaming = streaming
    entry.runtime_data = {"core": core, "speech": speech, "streaming_enabled": streaming,
                          "astra_audio": core_models.get("hermes_voice") == "astra",
                          "eou_enabled": eou_supported(models),
                          "session_supported": core_models.get("session_contract_version") == 1}
    await hass.config_entries.async_forward_entry_setups(entry, entry_platforms(entry))
    entry.async_on_unload(entry.add_update_listener(async_update_options))
    return True


async def async_update_options(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, entry_platforms(entry))
