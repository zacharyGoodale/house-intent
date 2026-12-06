"""House Intent speech service TTS with optional native Assist text/audio streaming."""
import io
import wave
from homeassistant.components.tts import TextToSpeechEntity, TTSAudioResponse
from homeassistant.exceptions import HomeAssistantError
from .client import ServiceError
from .phrases import spoken_phrases, spoken_text


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([JevTTS(entry)])


class JevTTS(TextToSpeechEntity):
    _attr_default_language = "en"
    _attr_supported_languages = ["en"]
    _attr_supported_options = []

    def __init__(self, entry):
        self.client = entry.runtime_data["speech"]
        self._attr_name = "House Intent text-to-speech"
        self._attr_unique_id = entry.entry_id + "-tts"
        self.streaming_enabled = entry.runtime_data.get("streaming_enabled") is True

    def async_supports_streaming_input(self):
        return self.streaming_enabled

    async def async_stream_tts_audio(self, request):
        if not self.streaming_enabled:
            return await super().async_stream_tts_audio(request)
        # HA may pass output conversion preferences; it owns applying them.
        conversion_options = {"preferred_format", "preferred_sample_rate", "preferred_sample_channels",
            "preferred_sample_bytes", "preferred_bitrate"}
        if request.language != "en" or set(request.options) - conversion_options:
            raise HomeAssistantError("Unsupported language or voice option")

        async def data_gen():
            source = spoken_phrases(request.message_gen)
            audio = self.client.speak_stream(source)
            try:
                header_sent = False
                async for chunk in audio:
                    if not header_sent:
                        # HA/Wyoming streaming convention: one zero-frame WAV header.
                        output = io.BytesIO()
                        with wave.open(output, "wb") as wav:
                            wav.setnchannels(1)
                            wav.setsampwidth(2)
                            wav.setframerate(24000)
                        yield output.getvalue()
                        header_sent = True
                    yield chunk
                if not header_sent:
                    raise ServiceError("Speech stream returned no audio")
            except (ServiceError, ValueError) as err:
                raise HomeAssistantError(str(err)) from err
            finally:
                await audio.aclose()
                await source.aclose()

        return TTSAudioResponse("wav", data_gen())

    async def async_get_tts_audio(self, message, language, options):
        try:
            if language != "en" or options:
                raise ServiceError("Unsupported language or voice option")
            return "wav", await self.client.speak(spoken_text(message))
        except ServiceError as err:
            raise HomeAssistantError(str(err)) from err
