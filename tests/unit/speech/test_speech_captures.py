import asyncio
import json
from pathlib import Path
import threading

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from house_intent.speech.app import Settings, create_app
from house_intent.speech.captures import AudioCapture
from .test_speech_api import FakeEngines, HEADERS, TOKEN, wav_bytes
from .test_speech_speakers import FakeSpeakers


def test_disabled_capture_does_not_create_directory(tmp_path):
    directory = tmp_path / 'captures'
    with TestClient(create_app(Settings((TOKEN,), capture_dir=str(directory)), FakeEngines())) as client:
        response = client.post('/v1/audio/transcriptions', headers=HEADERS,
                               files={'file': ('command.wav', wav_bytes())})
        assert response.json() == {'text': 'Turn on the light.'}
    assert not directory.exists()


@pytest.mark.parametrize('failure', [False, True])
def test_capture_preserves_wav_transcript_and_unconfirmed_identity(tmp_path, failure):
    class Engines(FakeEngines):
        def transcribe(self, path):
            if failure:
                raise RuntimeError('STT failed')
            return super().transcribe(path)
    directory = tmp_path / 'captures'
    settings = Settings((TOKEN,), capture_audio=True, capture_dir=str(directory))
    audio = wav_bytes()
    with TestClient(create_app(settings, Engines(), FakeSpeakers())) as client:
        assert client.post('/v1/audio/transcriptions', files={'file': ('command.wav', audio)}).status_code == 401
        assert client.post('/v1/audio/transcriptions', headers=HEADERS,
                           files={'file': ('bad.wav', b'invalid')}).status_code == 400
        assert list(directory.iterdir()) == []
        response = client.post('/v1/audio/transcriptions', headers=HEADERS,
                               files={'file': ('command.wav', audio)})
        assert response.status_code == (503 if failure else 200)
    record, = directory.iterdir()
    assert (record / 'audio.wav').read_bytes() == audio
    metadata = json.loads((record / 'metadata.json').read_text())
    assert metadata['text'] == (None if failure else 'Turn on the light.')
    assert metadata['duration_seconds'] == .1
    assert metadata['speaker_id'] is None
    assert metadata['suggested_speaker_id'] == 'alex'
    assert metadata['captured_at'].endswith('+00:00')
    assert directory.stat().st_mode & 0o777 == 0o700
    assert record.stat().st_mode & 0o777 == 0o700
    assert all(p.stat().st_mode & 0o777 == 0o600 for p in record.iterdir())


def test_capture_cap_and_failed_write_cleanup(tmp_path, monkeypatch):
    capture = AudioCapture(tmp_path, 2)
    capture.save(b'first', 'one', None, 1)
    capture.save(b'second', 'two', None, 1)
    capture.save(b'third', 'three', None, 1)
    assert sorted(p.read_bytes() for p in tmp_path.glob('capture-*/audio.wav')) == [b'first', b'second']
    capture.max_files = 3
    original = Path.write_bytes
    def fail_metadata(path, data):
        if path.name == 'metadata.json':
            raise OSError('private file path')
        return original(path, data)
    monkeypatch.setattr(Path, 'write_bytes', fail_metadata)
    with pytest.raises(OSError):
        capture.save(b'partial', 'three', None, 1)
    assert len(list(tmp_path.iterdir())) == 2


def test_capture_failure_does_not_break_transcription(tmp_path, monkeypatch, caplog):
    def fail(*args):
        raise OSError('private transcript or file path')
    monkeypatch.setattr(AudioCapture, 'save', fail)
    settings = Settings((TOKEN,), capture_audio=True, capture_dir=str(tmp_path))
    with TestClient(create_app(settings, FakeEngines())) as client:
        response = client.post('/v1/audio/transcriptions', headers=HEADERS,
                               files={'file': ('command.wav', wav_bytes())})
    assert response.json() == {'text': 'Turn on the light.'}
    assert 'private transcript' not in caplog.text + response.text


def test_cancelled_accepted_request_still_captures(tmp_path, monkeypatch):
    entered, release, saved = threading.Event(), threading.Event(), threading.Event()
    original = AudioCapture.save
    def save(self, *args):
        original(self, *args)
        saved.set()
    monkeypatch.setattr(AudioCapture, 'save', save)
    class Slow(FakeEngines):
        def transcribe(self, path):
            entered.set()
            assert release.wait(3)
            return super().transcribe(path)
    async def run():
        settings = Settings((TOKEN,), capture_audio=True, capture_dir=str(tmp_path))
        app = create_app(settings, Slow())
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
                request = asyncio.create_task(client.post('/v1/audio/transcriptions', headers=HEADERS,
                                                          files={'file': ('command.wav', wav_bytes())}))
                try:
                    assert await asyncio.to_thread(entered.wait, 3)
                    request.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await request
                    busy = await client.post('/v1/audio/transcriptions', headers=HEADERS,
                                             files={'file': ('command.wav', wav_bytes())})
                    assert busy.status_code == 429
                finally:
                    release.set()
                assert await asyncio.to_thread(saved.wait, 3)
        assert len(list(tmp_path.glob('capture-*/audio.wav'))) == 1
    asyncio.run(run())


def test_capture_settings(monkeypatch):
    monkeypatch.setenv('SPEECH_API_KEYS', TOKEN)
    monkeypatch.setenv('SPEECH_CAPTURE_AUDIO', 'true')
    monkeypatch.setenv('SPEECH_CAPTURE_MAX_FILES', '25')
    assert Settings.from_env().capture_audio
    assert Settings.from_env().capture_max_files == 25
    monkeypatch.setenv('SPEECH_CAPTURE_AUDIO', 'invalid')
    with pytest.raises(ValueError):
        Settings.from_env()
    with pytest.raises(ValueError):
        Settings((TOKEN,), capture_max_files=0)


def test_enroll_short_commands_requires_enough_total_speech(tmp_path, monkeypatch):
    from house_intent.speech import speakers
    profile = tmp_path / 'profiles.npz'
    monkeypatch.setattr(speakers, 'read_speech', lambda path: np.ones(2 * 16000))
    monkeypatch.setattr(speakers.SpeakerIdentifier, 'embed', lambda self, speech: np.eye(256)[0])
    args = ['speakers', '--profiles', str(profile), '--enroll', 'alex']
    monkeypatch.setattr('sys.argv', args + ['one.wav', 'two.wav'])
    with pytest.raises(SystemExit):
        speakers.main()
    assert not profile.exists()
    monkeypatch.setattr('sys.argv', args + [f'{i}.wav' for i in range(5)])
    speakers.main()
    assert speakers.load_profiles(profile)[0] == ['alex']
