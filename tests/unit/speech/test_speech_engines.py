import io
import sys
from types import ModuleType, SimpleNamespace
import wave
import numpy as np
from house_intent.speech.app import Settings
from house_intent.speech.engines import Engines


def test_lazy_parakeet(monkeypatch):
    module = ModuleType("parakeet_mlx")
    loaded = []
    module.from_pretrained = lambda name: loaded.append(name) or SimpleNamespace(transcribe=lambda path: SimpleNamespace(text="hello"))
    monkeypatch.setitem(sys.modules, "parakeet_mlx", module)
    settings = Settings(("x"*40,))
    engine = Engines(settings)
    assert engine.stt is None
    assert engine.transcribe("test.wav") == "hello"
    assert engine.transcribe("test.wav") == "hello"
    assert loaded == [settings.stt_model]


def test_chatterbox_adapter(monkeypatch):
    module = ModuleType("mlx_audio.tts.utils")
    calls = []
    def generate(**kwargs):
        calls.append(kwargs)
        yield SimpleNamespace(audio=np.array([-2.0, 0.0, 2.0]), sample_rate=24000)
    module.load_model = lambda name: SimpleNamespace(generate=generate)
    monkeypatch.setitem(sys.modules, "mlx_audio.tts.utils", module)
    engine = Engines(Settings(("x"*40,), reference_audio="/voice.wav", tts_backend="chatterbox"))
    with wave.open(io.BytesIO(engine.synthesize("Hello"))) as wav:
        assert wav.getframerate() == 24000
        samples = np.frombuffer(wav.readframes(3), dtype="<i2")
        assert samples.tolist() == [-32767, 0, 32767]
    assert calls[0]["ref_audio"] == "/voice.wav"
    assert calls[0]["text"] == "Hello"


def test_kokoro_preset_without_reference(monkeypatch):
    module = ModuleType("mlx_audio.tts.utils")
    calls = []
    def generate(**kwargs):
        calls.append(kwargs)
        yield SimpleNamespace(audio=np.array([0.1, -0.1]), sample_rate=24000)
    module.load_model = lambda name: SimpleNamespace(generate=generate)
    monkeypatch.setitem(sys.modules, "mlx_audio.tts.utils", module)
    engine = Engines(Settings(("x"*40,), tts_voice="bf_emma"))
    with wave.open(io.BytesIO(engine.synthesize("Hello"))) as wav:
        assert wav.getframerate() == 24000
        assert wav.getnframes() == 2
    assert calls[0]["voice"] == "bf_emma"
    assert calls[0]["lang_code"] == "b"
    assert "ref_audio" not in calls[0]


def test_tts_backend_environment(monkeypatch):
    monkeypatch.setenv("SPEECH_API_KEYS", "x" * 40)
    monkeypatch.delenv("SPEECH_TTS_MODEL", raising=False)
    monkeypatch.setenv("SPEECH_TTS_BACKEND", "kokoro")
    assert Settings.from_env().tts_model == "mlx-community/Kokoro-82M-bf16"
    monkeypatch.setenv("SPEECH_TTS_BACKEND", "chatterbox")
    assert Settings.from_env().tts_model == "mlx-community/chatterbox-multilingual-v3"


def test_chunks_are_incremental_and_close_backend():
    import threading
    from types import SimpleNamespace
    cancelled = threading.Event()
    entered = []
    closed = []
    def generate(**kwargs):
        try:
            entered.append(1)
            yield SimpleNamespace(audio=np.ones(2400, dtype=np.float32), sample_rate=24000)
            entered.append(2)
            yield SimpleNamespace(audio=np.ones(20, dtype=np.float32), sample_rate=24000)
        finally:
            closed.append(True)
    engine = Engines(Settings(("x" * 40,)))
    engine.tts = SimpleNamespace(generate=generate)
    chunks = engine.synthesize_chunks("Hello", cancelled)
    assert len(next(chunks)) == 2400
    assert entered == [1]
    cancelled.set()
    assert list(chunks) == []
    assert closed == [True]


def test_chunk_validation():
    import pytest
    from house_intent.speech.engines import OutputTooLong
    for audio, rate, expected in [
        (np.array([np.nan]), 24000, RuntimeError),
        (np.ones(2), 16000, RuntimeError),
        (np.array([]), 24000, RuntimeError),
        (np.zeros(24000 * 120 + 1), 24000, OutputTooLong),
    ]:
        engine = Engines(Settings(("x" * 40,)))
        engine.tts = SimpleNamespace(generate=lambda **kwargs: iter([SimpleNamespace(audio=audio, sample_rate=rate)]))
        with pytest.raises(expected):
            list(engine.synthesize_chunks("Hello"))


def test_cancelled_engine_never_loads_or_advances_next_segment(monkeypatch):
    import threading
    cancelled = threading.Event()
    cancelled.set()
    module = ModuleType("mlx_audio.tts.utils")
    def forbidden_load(name):
        raise AssertionError("Cancelled work must not load a model")
    module.load_model = forbidden_load
    monkeypatch.setitem(sys.modules, "mlx_audio.tts.utils", module)
    engine = Engines(Settings(("x" * 40,)))
    assert list(engine.synthesize_chunks("Hello", cancelled)) == []
    assert engine.tts is None

    cancelled.clear()
    entered, closed = [], []
    def generate(**kwargs):
        try:
            entered.append(1)
            yield SimpleNamespace(audio=np.ones(2), sample_rate=24000)
            entered.append(2)
            raise AssertionError("Cancelled work must not advance to the next segment")
        finally:
            closed.append(True)
    engine.tts = SimpleNamespace(generate=generate)
    chunks = engine.synthesize_chunks("Hello", cancelled)
    assert next(chunks) == b"\xff\x7f" * 2
    cancelled.set()
    assert list(chunks) == []
    assert entered == [1]
    assert closed == [True]


def test_parakeet_uses_validated_pcm_without_subprocess(monkeypatch, tmp_path):
    mlx = ModuleType("mlx")
    mlx.core = SimpleNamespace(array=np.array, float32=np.float32)
    monkeypatch.setitem(sys.modules, "mlx", mlx)
    monkeypatch.setitem(sys.modules, "mlx.core", mlx.core)
    audio = ModuleType("parakeet_mlx.audio")
    audio.get_logmel = lambda values, config: values
    monkeypatch.setitem(sys.modules, "parakeet_mlx.audio", audio)
    path = tmp_path / "input.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(np.array([-32768, 0, 16384, 32767], dtype="<i2").tobytes())

    def generate(samples):
        np.testing.assert_array_equal(samples, [-1, 0, 0.5, 32767 / 32768])
        return [SimpleNamespace(text="hello")]

    engine = Engines(Settings(("x" * 40,)))
    engine.stt = SimpleNamespace(preprocessor_config=SimpleNamespace(sample_rate=16000, hop_length=4),
                                 generate=generate)
    assert engine.transcribe(path) == "hello"
