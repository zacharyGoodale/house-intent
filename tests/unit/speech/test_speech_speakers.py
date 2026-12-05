import asyncio
import io
from pathlib import Path
import threading
import wave

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from house_intent.speech.app import Settings, create_app
from house_intent.speech.speakers import SpeakerIdentifier, load_profiles
from .test_speech_api import FakeEngines, HEADERS, TOKEN, wav_bytes


def profiles(tmp_path, vectors=None):
    path = tmp_path / 'speakers.npz'
    vectors = np.eye(256, dtype=np.float32)[:2] if vectors is None else vectors
    np.savez(path, names=['alex', 'sam'], embeddings=vectors)
    return path


def test_known_unknown_and_ambiguous(tmp_path):
    matcher = SpeakerIdentifier(profiles(tmp_path))
    query = np.eye(256, dtype=np.float32)
    assert matcher.match(query[0])['speaker_id'] == 'alex'
    assert matcher.match(query[1])['speaker_id'] == 'sam'
    assert matcher.match(query[2])['speaker_id'] is None
    ambiguous = .71 * query[0] + .70 * query[1]
    matcher.threshold = .5
    assert matcher.match(ambiguous / np.linalg.norm(ambiguous))['speaker_id'] is None
    matcher.threshold = SpeakerIdentifier().threshold
    assert matcher.match(.72 * query[0] + np.sqrt(1 - .72**2) * query[2])['speaker_id'] == 'alex'
    assert matcher.match(.69 * query[0] + np.sqrt(1 - .69**2) * query[2])['speaker_id'] is None
    # Even when only one person is enrolled, an unfamiliar voice must be rejected.
    matcher.names, matcher.vectors = ['alex'], query[:1]
    assert matcher.match(query[2])['speaker_id'] is None


def test_profiles_reject_corrupt_vectors(tmp_path):
    for vectors in [np.zeros((2, 256)), np.full((2, 256), np.nan), np.zeros((2, 4))]:
        with pytest.raises(ValueError):
            load_profiles(profiles(tmp_path, vectors))


def test_silence_and_short_speech_are_unknown(tmp_path, monkeypatch):
    from house_intent.speech import speakers
    matcher = SpeakerIdentifier(profiles(tmp_path))
    for speech in [np.empty(0), np.zeros(15000)]:
        monkeypatch.setattr(speakers, 'read_speech', lambda path: speech)
        assert matcher.identify('unused.wav') is None
    assert matcher.encoder is None  # Too little speech does not invoke the model.


class FakeSpeakers:
    loaded = False
    def warmup(self):
        self.loaded = True
    def identify(self, path):
        assert Path(path).exists()
        return 'alex'


def test_real_overlap_and_matching_thread_lifetime():
    stt_entered, speaker_entered = threading.Event(), threading.Event()
    paths, threads = [], []

    class Engines(FakeEngines):
        def transcribe(self, path):
            paths.append(Path(path))
            threads.append(threading.get_ident())
            stt_entered.set()
            assert speaker_entered.wait(3), 'Speaker work never ran alongside STT'
            return super().transcribe(path)

    class Speakers(FakeSpeakers):
        def identify(self, path):
            threads.append(threading.get_ident())
            speaker_entered.set()
            assert stt_entered.wait(3), 'STT never ran alongside speaker work'
            return super().identify(path)

    with TestClient(create_app(Settings((TOKEN,)), Engines(), Speakers())) as client:
        result = client.post('/v1/audio/transcriptions', headers=HEADERS,
                             files={'file': ('input.wav', wav_bytes())})
        assert result.json() == {'text': 'Turn on the light.', 'speaker_id': 'alex'}
        assert result.headers['cache-control'] == 'no-store'
        assert len(set(threads)) == 2
        assert paths and not paths[0].exists()
        assert client.get('/v1/models', headers=HEADERS).json()['data'][-1]['loaded']


def test_speaker_failure_keeps_transcript_private_details_out(caplog):
    class Speakers(FakeSpeakers):
        def identify(self, path):
            raise RuntimeError('private voice profile contents')
    with TestClient(create_app(Settings((TOKEN,)), FakeEngines(), Speakers())) as client:
        response = client.post('/v1/audio/transcriptions', headers=HEADERS,
                               files={'file': ('input.wav', wav_bytes())})
        assert response.json() == {'text': 'Turn on the light.', 'speaker_id': None}
        assert 'private voice profile' not in response.text + caplog.text


def test_cancel_and_stt_failure_wait_for_speaker_before_cleanup():
    async def scenario(fail_stt):
        entered, release = threading.Event(), threading.Event()
        paths = []
        class Engines(FakeEngines):
            def transcribe(self, path):
                if fail_stt:
                    raise RuntimeError('STT failed')
                return super().transcribe(path)
        class Speakers(FakeSpeakers):
            def identify(self, path):
                paths.append(Path(path))
                entered.set()
                assert release.wait(3)
                assert Path(path).exists(), 'WAV deleted while CPU model was still reading'
                return super().identify(path)
        app = create_app(Settings((TOKEN,)), Engines(), Speakers())
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
                pending = asyncio.create_task(client.post('/v1/audio/transcriptions', headers=HEADERS,
                                                         files={'file': ('input.wav', wav_bytes())}))
                try:
                    assert await asyncio.to_thread(entered.wait, 3)
                    if not fail_stt:
                        pending.cancel()
                        with pytest.raises(asyncio.CancelledError):
                            await pending
                    busy = await client.post('/v1/audio/speech', headers=HEADERS, json={'input': 'Hello'})
                    assert busy.status_code == 429
                    assert paths[0].exists()
                finally:
                    release.set()
                if fail_stt:
                    assert (await pending).status_code == 503
                # Wait for worker completion/callback, not a performance threshold.
                async with asyncio.timeout(3):
                    while True:
                        ready = await client.post('/v1/audio/speech', headers=HEADERS, json={'input': 'Hello'})
                        if ready.status_code != 429:
                            assert ready.status_code == 200
                            break
                        await asyncio.sleep(.001)
                assert not paths[0].exists()
    asyncio.run(scenario(False))
    asyncio.run(scenario(True))


def test_empty_transcript_has_no_speaker():
    class Empty(FakeEngines):
        def transcribe(self, path):
            return ''
    with TestClient(create_app(Settings((TOKEN,)), Empty(), FakeSpeakers())) as client:
        result = client.post('/v1/audio/transcriptions', headers=HEADERS,
                             files={'file': ('input.wav', wav_bytes())})
        assert result.json() == {'text': '', 'speaker_id': None}


def test_enrollment_preserves_existing_profiles(tmp_path, monkeypatch):
    from house_intent.speech import speakers
    path = profiles(tmp_path)
    monkeypatch.setattr(speakers, 'read_speech', lambda path: np.ones(6 * 16000))
    vector = np.eye(256, dtype=np.float32)[2]
    monkeypatch.setattr(SpeakerIdentifier, 'embed', lambda self, speech: vector)
    monkeypatch.setattr('sys.argv', ['speakers', '--profiles', str(path), '--enroll', 'lee', 'one.wav', 'two.wav'])
    speakers.main()
    names, vectors = load_profiles(path)
    assert names == ['alex', 'sam', 'lee']
    assert np.array_equal(vectors[-1], vector)
    assert path.stat().st_mode & 0o777 == 0o600
    assert len(list(tmp_path.glob('*.npz'))) == 1


def test_speaker_settings(monkeypatch):
    monkeypatch.setenv('SPEECH_API_KEYS', TOKEN)
    monkeypatch.setenv('SPEECH_SPEAKER_PROFILES', '/private/profiles.npz')
    monkeypatch.setenv('SPEECH_SPEAKER_THRESHOLD', '0.85')
    settings = Settings.from_env()
    assert settings.speaker_profiles == '/private/profiles.npz'
    assert settings.speaker_threshold == .85
    monkeypatch.setenv('SPEECH_SPEAKER_MARGIN', 'nan')
    with pytest.raises(ValueError):
        Settings.from_env()
