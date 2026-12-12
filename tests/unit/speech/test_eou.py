import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from house_intent.speech import eou
from house_intent.speech.app import Settings, create_app
from .test_speech_api import HEADERS, TOKEN, FakeEngines

FRAME = b"\x01\x00" * 512


def test_gate_only_mutes_after_speech_and_three_quiet_frames():
    gate = eou.NoiseGate.__new__(eou.NoiseGate)
    gate.seen, gate.quiet = False, 0
    for _ in range(6):
        assert gate.apply(FRAME, 0) == FRAME
    assert gate.apply(FRAME, .5) == FRAME
    for _ in range(3):
        assert gate.apply(FRAME, .09) == FRAME
    assert gate.apply(FRAME, .09) == bytes(1024)
    assert gate.apply(FRAME, .1) == FRAME


def test_eou_disabled_when_unconfigured_or_load_fails():
    for helper in ("", "/missing/helper"):
        with TestClient(create_app(Settings((TOKEN,), eou_helper=helper), FakeEngines())) as client:
            assert not client.get("/v1/models", headers=HEADERS).json()["capabilities"]["eou"]["enabled"]
            with pytest.raises(WebSocketDisconnect), client.websocket_connect(eou.PATH, headers=HEADERS):
                pass
            assert client.get("/healthz").status_code == 200


def test_private_single_stream_and_reset_between_commands(monkeypatch):
    from types import SimpleNamespace
    import base64
    calls = []

    async def start(self):
        self.gate = SimpleNamespace(reset=lambda: None, process=lambda frame: frame)
        self.process = SimpleNamespace(returncode=None)
        self.available = True

    async def exchange(self, line):
        calls.append(line)
        return {"reset": True} if line == b"reset" else {"eou": True}

    async def close(self):
        self.worker.shutdown()

    monkeypatch.setattr(eou.Detector, "start", start)
    monkeypatch.setattr(eou.Detector, "exchange", exchange)
    monkeypatch.setattr(eou.Detector, "close", close)
    with TestClient(create_app(Settings((TOKEN,), eou_helper="fake"), FakeEngines())) as client:
        for headers in [{}, {**HEADERS, "origin": "https://example.test"}]:
            with pytest.raises(WebSocketDisconnect), client.websocket_connect(eou.PATH, headers=headers):
                pass
        with client.websocket_connect(eou.PATH, headers=HEADERS) as ws:
            with pytest.raises(WebSocketDisconnect), client.websocket_connect(eou.PATH, headers=HEADERS):
                pass
            ws.send_bytes(b"x")
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()
        for _ in range(2):
            with client.websocket_connect(eou.PATH, headers=HEADERS) as ws:
                for n in range(1, 4):
                    ws.send_bytes(FRAME)
                    assert ws.receive_json() == {"frame": n, "stop": n == 3}
                with pytest.raises(WebSocketDisconnect):
                    ws.receive_json()
    assert calls == [b"reset"] + [b"reset", base64.b64encode((FRAME * 3)[:2560])] * 2
