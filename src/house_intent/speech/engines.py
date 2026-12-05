"""All model access happens on a single dedicated worker thread."""
import io
import wave
import numpy as np


class OutputTooLong(Exception):
    pass


class Engines:
    def __init__(self, settings):
        self.settings = settings
        self.stt = None
        self.tts = None

    def transcribe(self, path):
        if self.settings.stt_backend == "parakeet":
            if self.stt is None:
                from parakeet_mlx import from_pretrained
                self.stt = from_pretrained(self.settings.stt_model)
            return self.stt.transcribe(path).text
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
        if self.settings.tts_backend == "chatterbox" and not self.settings.reference_audio:
            raise RuntimeError("SPEECH_REFERENCE_AUDIO must be configured")
        if self.tts is None:
            from mlx_audio.tts.utils import load_model
            self.tts = load_model(self.settings.tts_model)
        if cancelled is not None and cancelled.is_set():
            return
        samples = 0
        emitted = False
        if self.settings.tts_backend == "kokoro":
            results = self.tts.generate(text=text, voice=self.settings.tts_voice,
                                        lang_code=self.settings.tts_voice[0], verbose=False)
        elif self.settings.tts_backend == "chatterbox":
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
                if samples > 24000 * 120:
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
