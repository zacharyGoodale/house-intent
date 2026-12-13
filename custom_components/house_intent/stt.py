"""Assist raw PCM to WAV transcription through the House Intent speech service."""
import asyncio
import json
import logging
from dataclasses import replace
from time import perf_counter

from homeassistant.components import stt
from homeassistant.components.assist_pipeline.vad import VoiceCommandSegmenter
from homeassistant.helpers import chat_session
from pymicro_vad import MicroVad
from .client import EOU_FRAME, ServiceError, Transcript


_TIMING = logging.getLogger("custom_components.house_intent.timing")


def elapsed_ms(start):
    return round((perf_counter() - start) * 1000, 1)


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([JevSTT(entry)])


class JevSTT(stt.SpeechToTextEntity):
    def __init__(self, entry):
        self.client = entry.runtime_data["speech"]
        self.followups = entry.runtime_data.setdefault("hermes_followups", set())
        self.astra_audio = entry.runtime_data.get("astra_audio") is True
        self.eou_enabled = entry.runtime_data.get("eou_enabled") is True
        self._attr_name = "House Intent speech-to-text"
        self._attr_unique_id = entry.entry_id + "-stt"

    @property
    def audio_processing(self):
        # Assist's external segmenter has a fixed 15 s timeout. Run the
        # same segmenter here so we can extend only the recording limit.
        return replace(super().audio_processing, requires_external_vad=False)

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

    async def _capture(self, stream, metrics=None):
        if metrics is None:
            metrics = {}
        metrics["endpoint"] = "assist" if self.eou_enabled else "disabled"
        start = perf_counter()
        # Keep the original PCM even if the detector falls behind or disconnects.
        pcm = bytearray()
        vad = MicroVad()
        segmenter = VoiceCommandSegmenter(timeout_seconds=30.0)
        checked = 0
        session = chat_session.current_session.get()
        waiting = bool(session and session.conversation_id in self.followups)
        if waiting:
            self.followups.remove(session.conversation_id)
            metrics["hermes_followup"] = True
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
                # MicroVad consumes 10 ms of mono PCM16 at 16 kHz.
                while checked + 320 <= len(pcm):
                    checked += 320
                    probability = vad.Process10ms(bytes(pcm[checked - 320:checked]))
                    if waiting:
                        if probability > segmenter.before_command_speech_threshold:
                            metrics["speech_start_ms"] = checked // 32
                            waiting = False
                        elif checked >= 8 * 32000:
                            metrics["endpoint"] = "followup_idle"
                            return b""
                    if not segmenter.process(0.01, probability):
                        del pcm[checked:]
                        metrics["stop_reason"] = "limit" if segmenter.timed_out else "silence"
                        return bytes(pcm)
                if detector is None:
                    continue
                if detected.done():
                    # Never rewind to a stale hint, even if audio arrived in a burst.
                    if "signal_ms" not in metrics:
                        lag = len(pcm) - detected.result()
                        metrics.update(signal_ms=detected.result() / 32, lag_ms=lag / 32)
                        if lag <= 5 * EOU_FRAME:
                            metrics["endpoint"] = "eou"
                            break
                        metrics["endpoint"] = "stale"
                    continue
                while not detector.done() and sent + EOU_FRAME <= len(pcm):
                    if frames.full():
                        metrics["endpoint"] = "backlog"
                        detector.cancel()
                        break
                    frames.put_nowait(bytes(pcm[sent:sent + EOU_FRAME]))
                    sent += EOU_FRAME
        finally:
            metrics.update(audio_ms=len(pcm) / 32, capture_ms=elapsed_ms(start))
            if detector is not None:
                detector.cancel()
                outcome, = await asyncio.gather(detector, return_exceptions=True)
                if isinstance(outcome, str):
                    metrics["endpoint"] = outcome
                elif isinstance(outcome, Exception):
                    metrics["endpoint"] = "detector_error"
                elif detected.done() and "signal_ms" not in metrics:
                    metrics.update(endpoint="late", signal_ms=detected.result() / 32)
        return bytes(pcm)

    async def async_process_audio_stream(self, metadata, stream):
        metrics = {"status": "error"}
        try:
            if not self.check_metadata(metadata):
                raise ServiceError("Unsupported audio metadata")
            audio = await self._capture(stream, metrics)
            if not audio and metrics.get("hermes_followup"):
                metrics.update(status="idle", words=0)
                return stt.SpeechResult("", stt.SpeechResultState.SUCCESS)
            start = perf_counter()
            try:
                text = await self.client.transcribe(audio)
            finally:
                metrics["stt_ms"] = elapsed_ms(start)
            if self.astra_audio and isinstance(text, Transcript) and text.strip():
                text.pcm = audio
            metrics.update(status="ok", words=len(text.split()))
            return stt.SpeechResult(text, stt.SpeechResultState.SUCCESS)
        except asyncio.CancelledError:
            metrics["status"] = "cancelled"
            raise
        except ServiceError:
            return stt.SpeechResult(None, stt.SpeechResultState.ERROR)
        finally:
            _TIMING.info("voice_capture %s", json.dumps(metrics, separators=(",", ":")))
