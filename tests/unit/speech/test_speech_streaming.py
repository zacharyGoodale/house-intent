import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from house_intent.speech.app import Settings, create_app
from .test_speech_api import FakeEngines, HEADERS, TOKEN

PATH = "/v1/audio/speech/stream"
START = {"type": "start", "version": 1, "request_id": "test-1"}


class Chunks(FakeEngines):
    def synthesize_chunks(self, text, cancelled=None):
        yield b"\x01\x00" * 1600


def client_for(engine=None, enabled=True):
    return TestClient(create_app(Settings((TOKEN,), streaming_enabled=enabled), engine or Chunks()))


def start(ws):
    ws.send_json(START)
    ready = ws.receive_json()
    assert ready["type"] == "ready"
    assert ready["phrase_credit"] == 2
    assert (ready["format"], ready["rate"], ready["channels"]) == ("pcm_s16le", 24000, 1)


def test_auth_origin_and_feature_gate():
    with client_for() as client:
        for headers in ({}, {**HEADERS, "Origin": "https://example.org"}):
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect(PATH, headers=headers):
                    pass
    with client_for(enabled=False) as client:
        assert client.get("/v1/models", headers=HEADERS).json()["capabilities"]["speech_stream"]["enabled"] is False
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(PATH, headers=HEADERS):
                pass


def test_pcm_arrives_before_generation_finishes_and_thread_finalization():
    release, entered = threading.Event(), threading.Event()
    thread_ids = []
    class Delayed(Chunks):
        def synthesize_chunks(self, text, cancelled=None):
            thread_ids.append(threading.get_ident())
            try:
                yield b"\x01\x00" * 1200
                entered.set()
                assert release.wait(5)
                yield b"\x02\x00" * 20
            finally:
                thread_ids.append(threading.get_ident())
    with client_for(Delayed()) as client:
        with client.websocket_connect(PATH, headers=HEADERS) as ws:
            start(ws)
            ws.send_json({"type": "phrase", "seq": 0, "text": "Hello."})
            ws.send_json({"type": "finish"})
            assert ws.receive_json() == {"type": "phrase_start", "seq": 0}
            assert ws.receive_bytes() == b"\x01\x00" * 1200
            assert entered.wait(5)
            assert not release.is_set()
            release.set()
            assert ws.receive_bytes() == b"\x02\x00" * 20
            assert ws.receive_json() == {"type": "phrase_end", "seq": 0, "samples": 1220}
            assert ws.receive_json() == {"type": "credit", "available": 2}
            assert ws.receive_json() == {"type": "done", "total_samples": 1220}
    assert len(set(thread_ids)) == 1
    assert thread_ids[0] != threading.get_ident()


@pytest.mark.parametrize("message,code", [
    ({"type": "phrase", "seq": 1, "text": "Hello"}, "invalid_phrase"),
    ({"type": "phrase", "seq": True, "text": "Hello"}, "invalid_phrase"),
    ({"type": "phrase", "seq": 0, "text": "x" * 241}, "invalid_phrase"),
    ({"type": "phrase", "seq": 0, "text": " "}, "invalid_phrase"),
    ({"type": "unexpected"}, "invalid_state"),
])
def test_invalid_protocol(message, code):
    with client_for() as client:
        with client.websocket_connect(PATH, headers=HEADERS) as ws:
            start(ws)
            ws.send_json(message)
            assert ws.receive_json() == {"type": "error", "code": code}


def test_empty_finish():
    with client_for() as client:
        with client.websocket_connect(PATH, headers=HEADERS) as ws:
            start(ws)
            ws.send_json({"type": "finish"})
            assert ws.receive_json() == {"type": "done", "total_samples": 0}


def test_cancellation_keeps_busy_until_worker_exits():
    entered, release, exited = threading.Event(), threading.Event(), threading.Event()
    class Slow(Chunks):
        def synthesize_chunks(self, text, cancelled=None):
            entered.set()
            try:
                assert release.wait(5)
                yield b"\0\0"
            finally:
                exited.set()
    with client_for(Slow()) as client:
        with client.websocket_connect(PATH, headers=HEADERS) as ws:
            start(ws)
            ws.send_json({"type": "phrase", "seq": 0, "text": "Hello"})
            assert ws.receive_json()["type"] == "phrase_start"
            assert entered.wait(5)
            ws.send_json({"type": "cancel"})
            assert ws.receive_json() == {"type": "cancelled"}
        assert client.post("/v1/audio/speech", headers=HEADERS, json={"input": "Hello"}).status_code == 429
        with client.websocket_connect(PATH, headers=HEADERS) as ws:
            assert ws.receive_json() == {"type": "error", "code": "busy"}
        release.set()
        assert exited.wait(5)
        # Callback runs on event loop after worker return; give it bounded opportunities.
        for _ in range(100):
            response = client.post("/v1/audio/speech", headers=HEADERS, json={"input": "Hello"})
            if response.status_code != 429:
                break
            time.sleep(0.01)
        assert response.status_code == 200


def test_session_reserves_gate_even_between_phrases():
    with client_for() as client:
        with client.websocket_connect(PATH, headers=HEADERS) as ws:
            start(ws)
            assert client.post("/v1/audio/speech", headers=HEADERS, json={"input": "Hello"}).status_code == 429
            ws.send_json({"type": "cancel"})
            assert ws.receive_json()["type"] == "cancelled"


def test_credit_cannot_be_exceeded():
    release = threading.Event()
    class Slow(Chunks):
        def synthesize_chunks(self, text, cancelled=None):
            assert release.wait(5)
            yield b"\0\0"
    try:
        with client_for(Slow()) as client:
            with client.websocket_connect(PATH, headers=HEADERS) as ws:
                start(ws)
                for seq in range(3):
                    ws.send_json({"type": "phrase", "seq": seq, "text": "Hello"})
                message = ws.receive_json()
                if message["type"] == "phrase_start":
                    message = ws.receive_json()
                assert message == {"type": "error", "code": "credit_exceeded"}
                release.set()
    finally:
        release.set()


@pytest.mark.parametrize("pcm", [b"x", b"", "not bytes"])
def test_engine_pcm_contract(pcm):
    class Invalid(Chunks):
        def synthesize_chunks(self, text, cancelled=None):
            yield pcm
    with client_for(Invalid()) as client:
        with client.websocket_connect(PATH, headers=HEADERS) as ws:
            start(ws)
            ws.send_json({"type": "phrase", "seq": 0, "text": "Hello"})
            assert ws.receive_json()["type"] == "phrase_start"
            assert ws.receive_json() == {"type": "error", "code": "engine_unavailable"}


def test_cumulative_audio_limit(monkeypatch):
    monkeypatch.setattr("house_intent.speech.streaming.MAX_SAMPLES", 2000)
    with client_for() as client:
        with client.websocket_connect(PATH, headers=HEADERS) as ws:
            start(ws)
            ws.send_json({"type": "phrase", "seq": 0, "text": "Hello"})
            ws.send_json({"type": "phrase", "seq": 1, "text": "Again"})
            assert ws.receive_json()["type"] == "phrase_start"
            assert len(ws.receive_bytes()) == 2400
            assert len(ws.receive_bytes()) == 800
            assert ws.receive_json()["type"] == "phrase_end"
            assert ws.receive_json()["type"] == "credit"
            assert ws.receive_json()["type"] == "phrase_start"
            assert ws.receive_json() == {"type": "error", "code": "audio_limit"}


def test_stalled_sender_unblocks_bounded_worker_queue(monkeypatch):
    import asyncio
    from house_intent.speech.streaming import register_streaming

    monkeypatch.setattr("house_intent.speech.streaming.SEND_TIMEOUT", 0.03)
    monkeypatch.setattr("house_intent.speech.streaming.PCM_QUEUE_SIZE", 2)
    generated = []
    closed = threading.Event()
    class Many(Chunks):
        def synthesize_chunks(self, text, cancelled=None):
            try:
                for index in range(10000):
                    generated.append(index)
                    yield b"\0\0" * 1200
            finally:
                closed.set()
    class App:
        def websocket(self, path):
            def decorate(handler):
                self.handler = handler
                return handler
            return decorate

    async def run():
        released = asyncio.Event()
        events = []
        messages = iter([START, {"type": "phrase", "seq": 0, "text": "Hello"}, {"type": "finish"}])
        class Socket:
            headers = {"authorization": HEADERS["Authorization"]}
            query_params = {}
            async def accept(self):
                pass
            async def receive(self):
                try:
                    return {"type": "websocket.receive", "text": __import__('json').dumps(next(messages))}
                except StopIteration:
                    await asyncio.Future()
            async def send_json(self, message):
                events.append(message)
            async def send_bytes(self, message):
                await asyncio.Future()  # transport never drains
            async def close(self):
                pass
        app = App()
        with ThreadPoolExecutor(max_workers=1) as executor:
            register_streaming(app, Settings((TOKEN,), streaming_enabled=True), Many(), executor,
                               lambda: True, released.set)
            await app.handler(Socket())
            await asyncio.wait_for(released.wait(), 2)
        assert events[-1] == {"type": "error", "code": "timeout"}
    asyncio.run(run())
    assert closed.is_set()
    assert len(generated) <= 4  # sending + two queued + one pending insertion


def test_shutdown_cancels_idle_session_and_releases_admission():
    import asyncio
    import json
    from house_intent.speech.streaming import register_streaming

    async def run():
        ready, released, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()
        class App:
            def websocket(self, path):
                def decorate(handler):
                    self.handler = handler
                    return handler
                return decorate
        class Socket:
            headers = {"authorization": HEADERS["Authorization"]}
            query_params = {}
            first = True
            async def accept(self):
                pass
            async def receive(self):
                if self.first:
                    self.first = False
                    return {"type": "websocket.receive", "text": json.dumps(START)}
                await asyncio.Future()
            async def send_json(self, message):
                ready.set()
            async def close(self):
                closed.set()
        app = App()
        with ThreadPoolExecutor(max_workers=1) as executor:
            shutdown = register_streaming(app, Settings((TOKEN,), streaming_enabled=True), Chunks(),
                                          executor, lambda: True, released.set)
            task = asyncio.create_task(app.handler(Socket()))
            await asyncio.wait_for(ready.wait(), 2)
            await asyncio.wait_for(shutdown(), 2)
            assert task.cancelled()
            assert released.is_set()
            assert closed.is_set()
    asyncio.run(run())


@pytest.mark.parametrize("model", [[], {}, None, 42])
def test_start_model_type_is_validated(model):
    with client_for() as client:
        with client.websocket_connect(PATH, headers=HEADERS) as ws:
            ws.send_json({**START, "model": model})
            assert ws.receive_json() == {"type": "error", "code": "invalid_start"}
