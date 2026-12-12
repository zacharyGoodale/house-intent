import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import hmac
import io
import logging
import os
from pathlib import Path
import re
import tempfile
import wave

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from . import eou
from .engines import Engines, OutputTooLong
from .streaming import register_streaming
from .timing import elapsed_ms, timing

MAX_FILE = 2 * 1024 * 1024
MAX_BODY = 3 * 1024 * 1024
# Backends that produce PCM incrementally; chatterbox renders whole utterances.
STREAMING_BACKENDS = frozenset({"kokoro", "elevenlabs"})


@dataclass
class Settings:
    api_keys: tuple[str, ...]
    stt_backend: str = "parakeet"
    stt_model: str = "mlx-community/parakeet-tdt-0.6b-v3"
    tts_model: str = "mlx-community/Kokoro-82M-bf16"
    reference_audio: str = ""
    tts_backend: str = "kokoro"
    tts_voice: str = "af_heart"
    streaming_enabled: bool = False
    eou_helper: str = ""
    eou_silero: str = ""
    speaker_profiles: str = ""
    speaker_threshold: float = 0.70
    speaker_margin: float = 0.10
    capture_audio: bool = False
    capture_dir: str = ".runtime/captures"
    capture_max_files: int = 200
    elevenlabs_api_key: str = field(default="", repr=False)
    elevenlabs_voice_id: str = ""
    elevenlabs_model: str = "eleven_flash_v2_5"
    elevenlabs_timeout: float = 3.0

    def __post_init__(self):
        if self.tts_backend == "elevenlabs":
            if not self.elevenlabs_api_key.strip():
                raise ValueError("SPEECH_ELEVENLABS_API_KEY is required for the elevenlabs backend")
            if not re.fullmatch(r"[A-Za-z0-9]{1,64}", self.elevenlabs_voice_id):
                raise ValueError("SPEECH_ELEVENLABS_VOICE_ID must be an ElevenLabs voice ID")
            if not re.fullmatch(r"[a-z0-9_]{1,64}", self.elevenlabs_model):
                raise ValueError("SPEECH_ELEVENLABS_MODEL must be an ElevenLabs model ID")
            if not 0.5 <= self.elevenlabs_timeout <= 30:
                raise ValueError("SPEECH_ELEVENLABS_TIMEOUT must be between 0.5 and 30 seconds")
        if not 0 <= self.speaker_threshold <= 1 or not 0 <= self.speaker_margin <= 1:
            raise ValueError("Speaker threshold and margin must be between 0 and 1")
        if self.capture_max_files < 1:
            raise ValueError("SPEECH_CAPTURE_MAX_FILES must be positive")
        if self.capture_audio and not self.capture_dir.strip():
            raise ValueError("SPEECH_CAPTURE_DIR must name a private directory")

    @classmethod
    def from_env(cls):
        keys = tuple(k.strip() for k in os.getenv("SPEECH_API_KEYS", "").split(",") if k.strip())
        if not keys or any(len(k) < 32 for k in keys):
            raise RuntimeError("Configure SPEECH_API_KEYS with keys of at least 32 characters")
        backend = os.getenv("SPEECH_STT_BACKEND", "parakeet")
        if backend not in {"parakeet", "whisper"}:
            raise RuntimeError("SPEECH_STT_BACKEND must be parakeet or whisper")
        default_model = ("mlx-community/parakeet-tdt-0.6b-v3" if backend == "parakeet"
                         else "mlx-community/whisper-large-v3-turbo")
        tts_backend = os.getenv("SPEECH_TTS_BACKEND", "kokoro")
        if tts_backend not in {"kokoro", "chatterbox", "elevenlabs"}:
            raise RuntimeError("SPEECH_TTS_BACKEND must be kokoro, chatterbox or elevenlabs")
        # ElevenLabs falls back to the local Kokoro model, so its model setting is Kokoro's.
        tts_default = ("mlx-community/chatterbox-multilingual-v3" if tts_backend == "chatterbox"
                       else "mlx-community/Kokoro-82M-bf16")
        capture = os.getenv("SPEECH_CAPTURE_AUDIO", "false").lower()
        if capture not in {"true", "false", "1", "0"}:
            raise ValueError("SPEECH_CAPTURE_AUDIO must be true or false")
        return cls(api_keys=keys, stt_backend=backend,
                   stt_model=os.getenv("SPEECH_STT_MODEL", default_model),
                   tts_model=os.getenv("SPEECH_TTS_MODEL", tts_default),
                   reference_audio=os.getenv("SPEECH_REFERENCE_AUDIO", ""),
                   tts_backend=tts_backend,
                   tts_voice=os.getenv("SPEECH_TTS_VOICE", "af_heart"),
                   streaming_enabled=os.getenv("SPEECH_STREAMING_ENABLED", "false").lower() == "true",
                   eou_helper=os.getenv("SPEECH_EOU_HELPER", "").strip(),
                   eou_silero=os.getenv("SPEECH_EOU_SILERO", "").strip(),
                   speaker_profiles=os.getenv("SPEECH_SPEAKER_PROFILES", ""),
                   speaker_threshold=float(os.getenv("SPEECH_SPEAKER_THRESHOLD", "0.70")),
                   speaker_margin=float(os.getenv("SPEECH_SPEAKER_MARGIN", "0.10")),
                   capture_audio=capture in {"true", "1"},
                   capture_dir=os.getenv("SPEECH_CAPTURE_DIR", ".runtime/captures"),
                   capture_max_files=int(os.getenv("SPEECH_CAPTURE_MAX_FILES", "200")),
                   elevenlabs_api_key=os.getenv("SPEECH_ELEVENLABS_API_KEY", "").strip(),
                   elevenlabs_voice_id=os.getenv("SPEECH_ELEVENLABS_VOICE_ID", "").strip(),
                   elevenlabs_model=os.getenv("SPEECH_ELEVENLABS_MODEL", "eleven_flash_v2_5").strip(),
                   elevenlabs_timeout=float(os.getenv("SPEECH_ELEVENLABS_TIMEOUT", "3.0")))


class BodyLimit:
    """Bound the received body before multipart parsing or JSON decoding."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > MAX_BODY:
                return await JSONResponse({"detail": "Request exceeds 3 MiB"}, 413)(scope, receive, send)
            if not message.get("more_body", False):
                break
        consumed = False
        async def replay():
            nonlocal consumed
            if consumed:
                return await receive()
            consumed = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}
        await self.app(scope, replay, send)


class SpeechRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input: str = Field(min_length=1, max_length=1000)
    model: str = "tts"
    voice: str = "default"
    response_format: str = "wav"


def create_app(settings=None, engines=None, speakers=None):
    settings = settings or Settings.from_env()
    engines = engines or Engines(settings)
    captures = None
    if settings.capture_audio:
        from .captures import AudioCapture
        captures = AudioCapture(settings.capture_dir, settings.capture_max_files)
    if speakers is None and settings.speaker_profiles:
        from .speakers import SpeakerIdentifier
        speakers = SpeakerIdentifier(settings.speaker_profiles, settings.speaker_threshold,
                                     settings.speaker_margin)
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="speech-inference")
    speaker_executor = (ThreadPoolExecutor(max_workers=1, thread_name_prefix="speaker-cpu")
                        if speakers is not None else None)
    busy = False
    detector = eou.Detector(settings) if settings.eou_helper else None

    @asynccontextmanager
    async def lifespan(app):
        try:
            if speaker_executor is not None:
                await asyncio.get_running_loop().run_in_executor(speaker_executor, speakers.warmup)
            if detector:
                await detector.start()
            yield
        finally:
            if detector:
                await detector.close()
            # The MLX worker waits for its speaker future before removing the WAV.
            await streaming_shutdown()
            await asyncio.to_thread(executor.shutdown, wait=True)
            if speaker_executor is not None:
                await asyncio.to_thread(speaker_executor.shutdown, wait=True)

    app = FastAPI(title="Mac mini speech", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.add_middleware(BodyLimit)
    if detector:
        app.add_api_websocket_route(eou.PATH, detector.socket)

    async def authorize(authorization: str | None = Header(default=None)):
        token = authorization[7:] if authorization and authorization.startswith("Bearer ") else ""
        valid = False
        for key in settings.api_keys:
            valid |= hmac.compare_digest(token.encode(), key.encode())
        if not valid:
            raise HTTPException(401, "Invalid bearer token")

    def acquire():
        nonlocal busy
        if busy:
            return False
        busy = True
        return True

    def release():
        nonlocal busy
        busy = False

    async def run_inference(function, *args):
        if not acquire():
            raise HTTPException(429, "Inference already in progress", headers={"Retry-After": "1"})
        future = asyncio.get_running_loop().run_in_executor(executor, function, *args)
        future.add_done_callback(lambda _: release())
        try:
            return await asyncio.shield(future)
        except OutputTooLong as exc:
            raise HTTPException(413, "Generated audio exceeds 120 seconds") from exc
        except Exception as exc:
            logging.getLogger(__name__).error("Speech engine failed: %s", type(exc).__name__)
            raise HTTPException(503, "Speech engine unavailable; check server configuration") from exc

    @app.get("/healthz")
    async def health():
        return {"status": "ok"}

    @app.get("/v1/models", dependencies=[Depends(authorize)])
    async def models():
        data = [{"id": "stt", "backend": settings.stt_backend,
                          "model": settings.stt_model, "loaded": engines.stt is not None},
                         {"id": "tts", "backend": settings.tts_backend,
                          "model": (settings.elevenlabs_model if settings.tts_backend == "elevenlabs"
                                    else settings.tts_model),
                          "loaded": engines.tts is not None or settings.tts_backend == "elevenlabs"}]
        if speakers is not None:
            data.append({"id": "speaker", "backend": "resemblyzer-cpu",
                         "model": "resemblyzer-0.1.4", "loaded": speakers.loaded})
        return {"data": data, "capabilities": {
            "eou": {"enabled": bool(detector and detector.available), "version": 1, "path": eou.PATH},
            "speech_stream": {
                "enabled": settings.streaming_enabled and settings.tts_backend in STREAMING_BACKENDS,
                "version": 1, "path": "/v1/audio/speech/stream",
                "format": "pcm_s16le", "rate": 24000, "channels": 1}}}

    @app.post("/v1/audio/transcriptions", dependencies=[Depends(authorize)])
    async def transcribe(file: UploadFile = File(), model: str = Form("stt")):
        if model not in {"stt", settings.stt_model}:
            raise HTTPException(400, "Unsupported STT model")
        data = await file.read(MAX_FILE + 1)
        await file.close()
        if len(data) > MAX_FILE:
            raise HTTPException(413, "Audio exceeds 2 MiB")
        try:
            with wave.open(io.BytesIO(data), "rb") as wav:
                if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) != (1, 2, 16000, "NONE"):
                    raise HTTPException(400, "Expected PCM16 mono 16000 Hz WAV")
                frames = wav.getnframes()
                if frames == 0:
                    raise HTTPException(400, "Audio is empty")
                if frames > 60 * 16000:
                    raise HTTPException(413, "Audio exceeds 60 seconds")
                if len(wav.readframes(frames)) != frames * 2:
                    raise HTTPException(400, "Truncated WAV")
        except (wave.Error, EOFError):
            raise HTTPException(400, "Invalid PCM WAV")
        # Worker owns lifetime: cancellation must not delete an in-flight input file.
        def infer():
            with timing("stt", settings.stt_backend) as (start, fields):
                fields["audio_ms"] = round(frames / 16)
                return transcribe_file(start, fields)

        def transcribe_file(start, fields):
            with tempfile.TemporaryDirectory(prefix="speech-") as directory:
                path = Path(directory) / "input.wav"
                path.write_bytes(data)
                text = None
                speaker_id = None
                speaker_future = (speaker_executor.submit(speakers.identify, path)
                                  if speaker_executor is not None else None)
                try:
                    text = engines.transcribe(str(path))
                finally:
                    fields["transcription_ms"] = elapsed_ms(start)
                    # Join even when STT fails or the HTTP caller disconnects.
                    if speaker_future is not None:
                        try:
                            speaker_id = speaker_future.result()
                        except Exception as exc:
                            logging.getLogger(__name__).warning(
                                "Speaker identification failed: %s", type(exc).__name__)
                        fields["speaker_wait_ms"] = round(elapsed_ms(start) - fields["transcription_ms"], 2)
                    if captures is not None:
                        try:
                            captures.save(data, text if isinstance(text, str) else None,
                                          speaker_id, frames / 16000)
                        except OSError as exc:
                            logging.getLogger(__name__).warning(
                                "Audio capture failed: %s", type(exc).__name__)
                return text, speaker_id
        text, speaker_id = await run_inference(infer)
        if not isinstance(text, str):
            raise HTTPException(503, "Speech engine returned invalid text")
        result = {"text": text}
        if speakers is not None:
            result["speaker_id"] = speaker_id if text.strip() else None
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.post("/v1/audio/speech", dependencies=[Depends(authorize)])
    async def speech(request: SpeechRequest):
        if (request.model not in {"tts", settings.tts_model} or request.voice != "default"
                or request.response_format != "wav" or not request.input.strip()):
            raise HTTPException(400, "Unsupported model, voice, format or blank input")
        data = await run_inference(engines.synthesize, request.input)
        try:
            with wave.open(io.BytesIO(data), "rb") as wav:
                frames = wav.getnframes()
                if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) != (1, 2, 24000, "NONE") or frames < 1:
                    raise wave.Error("Invalid output")
                if frames > 120 * 24000:
                    raise HTTPException(413, "Generated audio exceeds 120 seconds")
                if len(wav.readframes(frames)) != frames * 2:
                    raise wave.Error("Truncated output")
        except (wave.Error, EOFError, TypeError):
            raise HTTPException(503, "Speech engine returned invalid audio")
        return Response(data, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    streaming_shutdown = register_streaming(app, settings, engines, executor, acquire, release)
    return app
