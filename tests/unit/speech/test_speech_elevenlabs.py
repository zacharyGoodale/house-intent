import io
import json
import sys
import threading
from types import ModuleType, SimpleNamespace
import wave

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from house_intent.speech.app import Settings, create_app
from house_intent.speech.engines import Engines, OutputTooLong

KEY = "x" * 40
CLOUD = dict(tts_backend="elevenlabs", tts_voice="bm_daniel",
             elevenlabs_api_key="el-secret", elevenlabs_voice_id="Voice123")


def cloud_settings(**overrides):
    return Settings((KEY,), **{**CLOUD, **overrides})


def mock_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def kokoro(monkeypatch):
    """Fake local Kokoro so fallbacks are observable without MLX."""
    module = ModuleType("mlx_audio.tts.utils")
    calls = []

    def generate(**kwargs):
        calls.append(kwargs)
        yield SimpleNamespace(audio=np.array([0.5, -0.5]), sample_rate=24000)

    module.load_model = lambda name: calls.append({"model": name}) or SimpleNamespace(generate=generate)
    monkeypatch.setitem(sys.modules, "mlx_audio.tts.utils", module)
    return calls


def test_streams_pcm_and_regroups_odd_chunks(kokoro):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["key"] = request.headers["xi-api-key"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=b"\x01\x00\x02\x00\x03\x00")

    engine = Engines(cloud_settings(), http_client=mock_client(handler))
    pcm = b"".join(engine.synthesize_chunks("Hello"))
    assert pcm == b"\x01\x00\x02\x00\x03\x00"
    assert seen["url"] == "https://api.elevenlabs.io/v1/text-to-speech/Voice123/stream?output_format=pcm_24000"
    assert seen["key"] == "el-secret"
    assert seen["body"] == {"text": "Hello", "model_id": "eleven_flash_v2_5"}
    assert kokoro == []  # local model never loaded on the happy path


def test_odd_byte_carry_across_network_chunks():
    class Split(httpx.SyncByteStream):
        def __iter__(self):
            yield b"\x01"
            yield b"\x00\x02"
            yield b"\x00"

    engine = Engines(cloud_settings(), http_client=mock_client(lambda r: httpx.Response(200, stream=Split())))
    chunks = list(engine.synthesize_chunks("Hi"))
    assert all(len(c) % 2 == 0 and c for c in chunks)
    assert b"".join(chunks) == b"\x01\x00\x02\x00"


def test_frames_are_at_most_2400_bytes():
    engine = Engines(cloud_settings(), http_client=mock_client(lambda r: httpx.Response(200, content=b"\x00" * 6000)))
    chunks = list(engine.synthesize_chunks("Hi"))
    assert [len(c) for c in chunks] == [2400, 2400, 1200]


@pytest.mark.parametrize("response", [
    httpx.Response(401, content=b'{"detail":"bad key"}'),
    httpx.Response(429, content=b"quota"),
    httpx.Response(200, content=b""),
])
def test_falls_back_to_local_kokoro_before_audio(kokoro, response, caplog):
    engine = Engines(cloud_settings(), http_client=mock_client(lambda r: response))
    pcm = b"".join(engine.synthesize_chunks("Hello"))
    assert np.frombuffer(pcm, dtype="<i2").tolist() == [16383, -16383]
    generate = [c for c in kokoro if "voice" in c][0]
    assert generate["voice"] == "bm_daniel" and generate["lang_code"] == "b"
    assert "el-secret" not in caplog.text
    assert "using local Kokoro" in caplog.text


def test_network_failure_falls_back(kokoro):
    def handler(request):
        raise httpx.ConnectError("offline", request=request)

    engine = Engines(cloud_settings(), http_client=mock_client(handler))
    assert b"".join(engine.synthesize_chunks("Hello"))
    assert any("voice" in c for c in kokoro)


def test_failure_after_audio_does_not_splice_voices(kokoro):
    class Broken(httpx.SyncByteStream):
        def __iter__(self):
            yield b"\x00" * 100
            raise httpx.ReadTimeout("stalled")

    engine = Engines(cloud_settings(), http_client=mock_client(lambda r: httpx.Response(200, stream=Broken())))
    chunks = engine.synthesize_chunks("Hello")
    assert next(chunks) == b"\x00" * 100
    with pytest.raises(httpx.ReadTimeout):
        next(chunks)
    assert not any("voice" in c for c in kokoro)


def test_audio_limit_is_not_masked_by_fallback(kokoro, monkeypatch):
    monkeypatch.setattr("house_intent.speech.engines.MAX_SAMPLES", 10)
    engine = Engines(cloud_settings(), http_client=mock_client(lambda r: httpx.Response(200, content=b"\x00" * 40)))
    with pytest.raises(OutputTooLong):
        list(engine.synthesize_chunks("Hello"))
    assert not any("voice" in c for c in kokoro)


def test_cancellation_stops_cloud_stream():
    stop = threading.Event()
    engine = Engines(cloud_settings(), http_client=mock_client(lambda r: httpx.Response(200, content=b"\x00" * 6000)))
    chunks = engine.synthesize_chunks("Hello", stop)
    next(chunks)
    stop.set()
    assert list(chunks) == []


def test_whole_wav_endpoint_uses_cloud_voice():
    engine = Engines(cloud_settings(), http_client=mock_client(lambda r: httpx.Response(200, content=b"\x10\x00" * 4)))
    with wave.open(io.BytesIO(engine.synthesize("Hello"))) as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getnframes()) == (24000, 1, 4)


def test_environment_and_validation(monkeypatch):
    monkeypatch.setenv("SPEECH_API_KEYS", KEY)
    monkeypatch.setenv("SPEECH_TTS_BACKEND", "elevenlabs")
    monkeypatch.setenv("SPEECH_TTS_VOICE", "bm_daniel")
    monkeypatch.delenv("SPEECH_TTS_MODEL", raising=False)
    monkeypatch.setenv("SPEECH_ELEVENLABS_API_KEY", "el-secret")
    monkeypatch.setenv("SPEECH_ELEVENLABS_VOICE_ID", "Voice123")
    settings = Settings.from_env()
    assert settings.tts_model == "mlx-community/Kokoro-82M-bf16"  # local fallback model
    assert settings.elevenlabs_model == "eleven_flash_v2_5"
    assert "el-secret" not in repr(settings)
    monkeypatch.setenv("SPEECH_ELEVENLABS_VOICE_ID", "../v1/user")
    with pytest.raises(ValueError):
        Settings.from_env()
    monkeypatch.setenv("SPEECH_ELEVENLABS_VOICE_ID", "Voice123")
    monkeypatch.setenv("SPEECH_ELEVENLABS_API_KEY", "")
    with pytest.raises(ValueError):
        Settings.from_env()


def test_models_advertise_streaming_for_cloud_backend():
    app = create_app(cloud_settings(streaming_enabled=True), engines=SimpleNamespace(stt=None, tts=None))
    with TestClient(app) as client:
        body = client.get("/v1/models", headers={"Authorization": f"Bearer {KEY}"}).json()
    tts = [m for m in body["data"] if m["id"] == "tts"][0]
    assert tts["loaded"] is True and tts["backend"] == "elevenlabs"
    assert body["capabilities"]["speech_stream"]["enabled"] is True


@pytest.mark.parametrize("status", [200, 429])
def test_phrase_timing_includes_first_audio_and_fallback(status, caplog, kokoro):
    caplog.set_level("INFO", logger="house_intent.speech.timing")
    client = mock_client(lambda r: httpx.Response(status, content=b"\0\0"))
    engine = Engines(cloud_settings(), http_client=client)
    assert engine.synthesize("private phrase")
    entries = [json.loads(m.removeprefix("speech_timing ")) for m in caplog.messages
               if m.startswith("speech_timing ")]
    entry, = entries
    assert entry["backend"] == "elevenlabs" and entry["status"] == "ok"
    assert entry["fallback"] == (status == 429)
    assert 0 <= entry.get("fallback_at_ms", 0) <= entry["first_audio_ms"] <= entry["total_ms"]
    assert all(value not in caplog.text for value in ("private phrase", "el-secret", "Voice123"))


def test_abandoned_phrase_is_not_counted_as_success(caplog):
    caplog.set_level("INFO", logger="house_intent.speech.timing")
    engine = Engines(cloud_settings(), http_client=mock_client(lambda r: httpx.Response(200, content=b"\0\0")))
    chunks = engine.synthesize_chunks("private phrase")
    next(chunks)
    chunks.close()
    assert '"status":"cancelled"' in caplog.text


def test_latency_report_separates_cloud_fallback_and_errors(capsys):
    from scripts.speech_latency import report
    common = dict(backend="elevenlabs", status="ok", fallback=False)
    report([{**common, "first_audio_ms": 100}, {**common, "first_audio_ms": 200},
            {**common, "first_audio_ms": 1200, "fallback": True},
            {**common, "first_audio_ms": 20, "status": "error"},
            {**common, "first_audio_ms": None, "status": "cancelled"}])
    output = capsys.readouterr().out
    assert "errors 1  cancelled 1" in output
    assert "fallback attempts 1/5 (20.0%)" in output
    assert "first_audio_ms (n=2)  median 150.0 ms  p95 200.0 ms" in output
