"""Assist raw PCM to WAV transcription through the House Intent speech service."""
import asyncio

from homeassistant.components import stt
from .client import EOU_FRAME, ServiceError


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([JevSTT(entry)])


class JevSTT(stt.SpeechToTextEntity):
    def __init__(self, entry):
        self.client = entry.runtime_data["speech"]
        self.eou_enabled = entry.runtime_data.get("eou_enabled") is True
        self._attr_name = "House Intent speech-to-text"
        self._attr_unique_id = entry.entry_id + "-stt"

    @property
    def supported_languages(self):
        return ["en"]

    @property
    def supported_formats(self):
        return [stt.AudioFormats.WAV]

    @property
    def supported_codecs(self):
        return [stt.AudioCodecs.PCM]

    @property
    def supported_bit_rates(self):
        return [stt.AudioBitRates.BITRATE_16]

    @property
    def supported_sample_rates(self):
        return [stt.AudioSampleRates.SAMPLERATE_16000]

    @property
    def supported_channels(self):
        return [stt.AudioChannels.CHANNEL_MONO]

    async def _capture(self, stream):
        # Keep the original PCM even if the detector falls behind or disconnects.
        pcm = bytearray()
        sent = 0
        detector = None
        if self.eou_enabled:
            frames = asyncio.Queue(maxsize=32)
            detected = asyncio.get_running_loop().create_future()
            detector = asyncio.create_task(self.client.detect_end(frames, detected))
        try:
            async for chunk in stream:
                if len(pcm) + len(chunk) > 60 * 16000 * 2:
                    raise ServiceError("Utterance exceeds 60 seconds")
                pcm.extend(chunk)
                if detector is None:
                    continue
                if detected.done():
                    # Never rewind to a stale hint, even if audio arrived in a burst.
                    if len(pcm) - detected.result() <= 5 * EOU_FRAME:
                        break
                    continue
                while not detector.done() and sent + EOU_FRAME <= len(pcm):
                    if frames.full():
                        detector.cancel()
                        break
                    frames.put_nowait(bytes(pcm[sent:sent + EOU_FRAME]))
                    sent += EOU_FRAME
        finally:
            if detector is not None:
                detector.cancel()
                await asyncio.gather(detector, return_exceptions=True)
        return bytes(pcm)

    async def async_process_audio_stream(self, metadata, stream):
        try:
            if not self.check_metadata(metadata):
                raise ServiceError("Unsupported audio metadata")
            text = await self.client.transcribe(await self._capture(stream))
            return stt.SpeechResult(text, stt.SpeechResultState.SUCCESS)
        except ServiceError:
            return stt.SpeechResult(None, stt.SpeechResultState.ERROR)
