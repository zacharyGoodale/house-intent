"""All model access happens on a single dedicated worker thread."""
import io
import logging
import wave
import numpy as np

from .timing import elapsed_ms, timing

_LOGGER = logging.getLogger(__name__)
ELEVENLABS_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice}/stream"
MAX_SAMPLES = 24000 * 120


class OutputTooLong(Exception):
    pass


class CloudTTSError(Exception):
    """A cloud voice failed before producing audio (never carries credentials)."""


def _describe(exc):
    return str(exc) if isinstance(exc, CloudTTSError) else type(exc).__name__


class Engines:
    def __init__(self, settings, http_client=None):
        self.settings = settings
        self.stt = None
        self.tts = None
        self.http = http_client

    def transcribe(self, path):
        if self.settings.stt_backend == "parakeet":
            if self.stt is None:
                from parakeet_mlx import from_pretrained
                self.stt = from_pretrained(self.settings.stt_model)
            # The API already validated 16 kHz mono PCM16. Parakeet's file loader
            # launches FFmpeg to obtain the same samples on every request.
            config = getattr(self.stt, "preprocessor_config", None)
            if getattr(config, "sample_rate", None) != 16000:
                return self.stt.transcribe(path).text
            import mlx.core as mx
            from parakeet_mlx.audio import get_logmel
            with wave.open(str(path), "rb") as wav:
                pcm = wav.readframes(wav.getnframes())
            samples = np.frombuffer(pcm, dtype="<i2")
            if len(samples) < config.hop_length:
                raise ValueError("Too few audio samples for Parakeet")
            audio = mx.array(samples).astype(mx.float32) / 32768.0
            return self.stt.generate(get_logmel(audio, config))[0].text
        if self.settings.stt_backend == "whisper":
            import mlx_whisper
            result = mlx_whisper.transcribe(path, path_or_hf_repo=self.settings.stt_model)
            self.stt = True  # mlx-whisper owns its internal model cache
            return result["text"].strip()
        raise RuntimeError("Unsupported STT backend")

    def synthesize_chunks(self, text, cancelled=None):
        """Yield PCM on the inference thread; cancellation takes effect between yields."""
        if cancelled is not None and cancelled.is_set():
            return
        with timing("tts", self.settings.tts_backend) as (start, fields):
            fields["fallback"] = False
            fields["first_audio_ms"] = None
            for chunk in self._synthesize(text, cancelled, fields, start):
                if fields["first_audio_ms"] is None:
                    fields["first_audio_ms"] = elapsed_ms(start)
                yield chunk
            if cancelled is not None and cancelled.is_set():
                fields["status"] = "cancelled"

    def _synthesize(self, text, cancelled, fields, start):
        if self.settings.tts_backend != "elevenlabs":
            yield from self._local_chunks(text, cancelled, self.settings.tts_backend)
            return
        emitted = False
        try:
            for chunk in self._elevenlabs_chunks(text, cancelled):
                emitted = True
                yield chunk
            return
        except OutputTooLong:
            raise
        except Exception as exc:
            # Audio already played cannot be spliced with another voice; fail the reply.
            if emitted:
                raise
            fields.update(fallback=True, fallback_at_ms=elapsed_ms(start))
            _LOGGER.warning("ElevenLabs unavailable (%s); using local Kokoro voice", _describe(exc))
        yield from self._local_chunks(text, cancelled, "kokoro")

    def _elevenlabs_chunks(self, text, cancelled):
        """Stream 24 kHz PCM16 from ElevenLabs, regrouped into even 2400-byte frames."""
        import httpx
        if self.http is None:
            timeout = self.settings.elevenlabs_timeout
            # Reused keep-alive connections avoid a TLS handshake on every reply.
            self.http = httpx.Client(timeout=httpx.Timeout(timeout, connect=timeout))
        url = ELEVENLABS_URL.format(voice=self.settings.elevenlabs_voice_id)
        body = {"text": text, "model_id": self.settings.elevenlabs_model}
        headers = {"xi-api-key": self.settings.elevenlabs_api_key, "Accept": "audio/pcm"}
        samples = 0
        carry = b""
        with self.http.stream("POST", url, params={"output_format": "pcm_24000"},
                              json=body, headers=headers) as response:
            if response.status_code != 200:
                raise CloudTTSError(f"HTTP {response.status_code}")
            for data in response.iter_bytes():
                if cancelled is not None and cancelled.is_set():
                    return
                data = carry + data
                usable = len(data) - len(data) % 2
                carry = data[usable:]
                samples += usable // 2
                if samples > MAX_SAMPLES:
                    raise OutputTooLong()
                for offset in range(0, usable, 2400):
                    if cancelled is not None and cancelled.is_set():
                        return
                    yield data[offset:min(offset + 2400, usable)]
        if not samples:
            raise CloudTTSError("no audio")

    def _local_chunks(self, text, cancelled, backend):
        if cancelled is not None and cancelled.is_set():
            return
        if backend == "chatterbox" and not self.settings.reference_audio:
            raise RuntimeError("SPEECH_REFERENCE_AUDIO must be configured")
        if self.tts is None:
            from mlx_audio.tts.utils import load_model
            self.tts = load_model(self.settings.tts_model)
        if cancelled is not None and cancelled.is_set():
            return
        samples = 0
        emitted = False
        if backend == "kokoro":
            results = self.tts.generate(text=text, voice=self.settings.tts_voice,
                                        lang_code=self.settings.tts_voice[0], verbose=False)
        elif backend == "chatterbox":
            results = self.tts.generate(text=text, ref_audio=self.settings.reference_audio,
                                        max_tokens=1000, verbose=False)
        else:
            raise RuntimeError("Unsupported TTS backend")
        results = iter(results)
        try:
            while True:
                if cancelled is not None and cancelled.is_set():
                    return
                try:
                    result = next(results)
                except StopIteration:
                    break
                if cancelled is not None and cancelled.is_set():
                    return
                audio = np.asarray(result.audio, dtype=np.float32).reshape(-1)
                if not np.isfinite(audio).all():
                    raise RuntimeError("TTS produced non-finite samples")
                if result.sample_rate != 24000:
                    raise RuntimeError("TTS backend violated 24kHz contract")
                samples += audio.size
                if samples > MAX_SAMPLES:
                    raise OutputTooLong()
                pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
                for offset in range(0, len(pcm), 2400):
                    if cancelled is not None and cancelled.is_set():
                        return
                    emitted = True
                    yield pcm[offset:offset + 2400]
            if not emitted:
                raise RuntimeError("TTS returned no audio")
        finally:
            if hasattr(results, "close"):
                results.close()

    def synthesize(self, text):
        pcm = b"".join(self.synthesize_chunks(text))
        output = io.BytesIO()
        with wave.open(output, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(24000)
            wav.writeframes(pcm)
        return output.getvalue()
