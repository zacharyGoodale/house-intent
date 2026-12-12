import io
import threading
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from house_intent.speech.app import Settings, create_app

TOKEN = "k" * 40
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def wav_bytes(rate=16000, frames=1600):
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"\0\0" * frames)
    return out.getvalue()


class FakeEngines:
    stt = None
    tts = None
    def transcribe(self, path):
        assert Path(path).exists()
        self.stt = True
        return "Turn on the light."
    def synthesize(self, text):
        self.tts = True
        return wav_bytes(24000)


@pytest.fixture
def client():
    with TestClient(create_app(Settings((TOKEN,)), FakeEngines())) as client:
        yield client


def test_auth_health_models(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/v1/models").status_code == 401
    assert client.get("/v1/models", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/v1/models", headers=HEADERS).json()["data"][0]["loaded"] is False


def test_transcription_and_cleanup(client):
    response = client.post("/v1/audio/transcriptions", headers=HEADERS,
                           files={"file": ("input.wav", wav_bytes(), "audio/wav")})
    assert response.json() == {"text": "Turn on the light."}
    assert client.get("/v1/models", headers=HEADERS).json()["data"][0]["loaded"] is True


@pytest.mark.parametrize("audio,status", [(b"garbage", 400), (wav_bytes(24000), 400),
    (wav_bytes(frames=0), 400), (wav_bytes(frames=960001), 413), (b"x" * (2*1024*1024+1), 413)])
def test_invalid_audio(client, audio, status):
    assert client.post("/v1/audio/transcriptions", headers=HEADERS,
                       files={"file": ("input.wav", audio)}).status_code == status


def test_speech(client):
    response = client.post("/v1/audio/speech", headers=HEADERS, json={"input": "Hello."})
    assert response.headers["content-type"] == "audio/wav"
    with wave.open(io.BytesIO(response.content)) as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 24000)
    assert client.post("/v1/audio/speech", headers=HEADERS,
                       json={"input": "hello", "voice": "../../secret"}).status_code == 400
    assert client.post("/v1/audio/speech", headers=HEADERS, json={"input": "x"*1001}).status_code == 422
    assert client.post("/v1/audio/speech", headers=HEADERS, json={"input": " "}).status_code == 400
    assert client.post("/v1/audio/speech", headers=HEADERS,
                       content=b"x" * (3*1024*1024+1)).status_code == 413


def test_capacity_and_engine_failure():
    entered, release = threading.Event(), threading.Event()
    class Slow(FakeEngines):
        def synthesize(self, text):
            entered.set()
            assert release.wait(5)
            raise RuntimeError("Private detail")
    with TestClient(create_app(Settings((TOKEN,)), Slow())) as client:
        with ThreadPoolExecutor() as pool:
            first = pool.submit(client.post, "/v1/audio/speech", headers=HEADERS, json={"input": "Hello"})
            assert entered.wait(5)
            busy = client.post("/v1/audio/speech", headers=HEADERS, json={"input": "Hello"})
            assert busy.status_code == 429
            assert busy.headers["retry-after"] == "1"
            release.set()
            response = first.result()
            assert response.status_code == 503
            assert "Private detail" not in response.text


def test_engine_output_contract():
    class Invalid(FakeEngines):
        def transcribe(self, path):
            return None
        def synthesize(self, text):
            return wav_bytes(16000)
    with TestClient(create_app(Settings((TOKEN,)), Invalid())) as client:
        assert client.post("/v1/audio/speech", headers=HEADERS, json={"input": "Hello"}).status_code == 503
        assert client.post("/v1/audio/transcriptions", headers=HEADERS,
                           files={"file": ("input.wav", wav_bytes())}).status_code == 503


def test_stt_timing_is_metadata_only(client, caplog):
    import json
    caplog.set_level("INFO", logger="house_intent.speech.timing")
    result = client.post("/v1/audio/transcriptions", headers=HEADERS,
                         files={"file": ("private.wav", wav_bytes(), "audio/wav")})
    assert result.status_code == 200
    entry, = [json.loads(m.removeprefix("speech_timing ")) for m in caplog.messages
              if m.startswith("speech_timing ")]
    assert entry["audio_ms"] == 100 and entry["operation"] == "stt"
    assert 0 <= entry["transcription_ms"] <= entry["total_ms"]
    assert all(value not in caplog.text for value in ("private.wav", TOKEN, result.json()["text"]))
