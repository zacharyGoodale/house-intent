"""Speaker identity, voice session modes, routing events and clock answers (ported from the streaming bridge)."""
import json
from datetime import datetime

import pytest
from aiohttp.test_utils import TestClient, TestServer

from house_intent.replies import render_template as render
from house_intent.server import UserRuntime, create_app
from house_intent.session import SessionStore
from tests.fakes import FakeJev
from tests.unit.test_core import make_core

KEY = "test-bridge-key-" * 3
AUTH = {"Authorization": "Bearer " + KEY}


@pytest.fixture
async def bridge():
    core, ha = await make_core(FakeJev({"intent": "device_control", "scope": "one_named",
                                        "target": "light.alder", "light_action": "turn_off"}))
    users = {"u1": UserRuntime(core, "riley")}
    client = TestClient(TestServer(create_app(users, KEY)))
    await client.start_server()
    yield client, core, ha
    await client.close()


def payload(**extra):
    return {"text": "turn off alder", "user_id": "u1", "conversation_id": "c1", "speaker_area": None, **extra}


async def test_models_advertise_stream_and_session_contracts(bridge):
    client, *_ = bridge
    body = await (await client.get("/v1/models", headers=AUTH)).json()
    assert body["stream_contract_version"] == 1 and body["session_contract_version"] == 1


async def test_speaker_id_is_accepted_validated_and_overrides_mapped_person(bridge, monkeypatch):
    client, core, _ = bridge
    seen = []
    original = core.handle
    async def spy(text, **kwargs):
        seen.append(kwargs["person"])
        return await original(text, **kwargs)
    monkeypatch.setattr(core, "handle", spy)
    assert (await client.post("/v1/conversation", json=payload(speaker_id="riley"), headers=AUTH)).status == 200
    assert (await client.post("/v1/conversation", json=payload(speaker_id=None), headers=AUTH)).status == 200
    assert (await client.post("/v1/conversation", json=payload(), headers=AUTH)).status == 200
    assert seen == ["riley", None, "riley"]  # explicit null = unknown speaker; absent = the user's mapping
    for bad in ("", " riley", "x" * 129, 7):
        assert (await client.post("/v1/conversation", json=payload(speaker_id=bad), headers=AUTH)).status == 400
    assert (await client.post("/v1/conversation", json=payload(routing_events="yes"), headers=AUTH)).status == 400


async def test_result_reports_agent_and_session_mode(bridge):
    client, *_ = bridge
    body = await (await client.post("/v1/conversation", json=payload(), headers=AUTH)).json()
    assert body["agent"] == "jev" and body["session_mode"] == "simple" and body["outcome"] == "executed"


async def test_session_control_lease_and_validation(bridge):
    client, core, _ = bridge
    caps = await (await client.post("/v1/session", json={"user_id": "u1", "action": "capabilities"}, headers=AUTH)).json()
    assert caps["supported"] is True and caps["expert_available"] is False and caps["lease_seconds"] == 60
    start = await (await client.post("/v1/session", json={"user_id": "u1", "conversation_id": "c1",
                                                         "action": "start", "mode": "simple"}, headers=AUTH)).json()
    assert start["session_active"] is True and start["session_mode"] == "simple"
    # Expert mode needs a sticky (Hermes) backend; NullLuna has none.
    assert (await client.post("/v1/session", json={"user_id": "u1", "conversation_id": "c1", "action": "start",
                                                  "mode": "expert"}, headers=AUTH)).status == 403
    end = await (await client.post("/v1/session", json={"user_id": "u1", "conversation_id": "c1",
                                                       "action": "end"}, headers=AUTH)).json()
    assert end["session_active"] is False
    assert (await client.post("/v1/session", json={"user_id": "nobody", "action": "capabilities"},
                              headers=AUTH)).status == 403
    for bad in ({"user_id": "u1", "action": "explode"}, {"user_id": "u1", "action": "start", "mode": "x",
                                                         "conversation_id": "c1"},
                {"user_id": "u1", "action": "start"}, {"user_id": "u1", "action": "start", "extra": 1}):
        assert (await client.post("/v1/session", json=bad, headers=AUTH)).status in (400, 403)
    assert (await client.post("/v1/session", json={"user_id": "u1", "action": "capabilities"})).status == 401


async def test_stream_emits_agent_text_result_done_in_sequence(bridge):
    client, *_ = bridge
    response = await client.post("/v1/conversation/stream", json=payload(routing_events=True), headers=AUTH)
    assert response.status == 200 and response.headers["Content-Type"].startswith("text/event-stream")
    frames = [f for f in (await response.text()).split("\n\n") if f]
    events = [(f.split("\n")[0].removeprefix("event: "), json.loads(f.split("\n")[1].removeprefix("data: ")))
              for f in frames]
    kinds = [kind for kind, _ in events]
    assert kinds[0] == "agent" and events[0][1]["agent"] == "jev"
    assert kinds[-2:] == ["result", "done"] and "text" in kinds
    assert [data["seq"] for _, data in events] == list(range(len(events)))
    text = "".join(data["text"] for kind, data in events if kind == "text")
    assert text == events[-2][1]["reply"]


async def test_voice_followup_keeps_recent_target_across_speaker_labels(bridge):
    client, core, ha = bridge
    await client.post("/v1/conversation", json=payload(speaker_id="riley"), headers=AUTH)
    core.jev._answers = {"intent": "device_control", "scope": "recent", "light_action": "turn_on"}
    reply = await client.post("/v1/conversation", json=payload(text="Turn it on", speaker_id=None), headers=AUTH)
    assert (await reply.json())["outcome"] == "executed"
    assert ha.calls[-1].describe() == "light.turn_on light.alder {}"


def test_voice_lease_expires():
    now = [0.0]
    store = SessionStore(clock=lambda: now[0])
    store.voice_control("c", "start", "simple")
    assert store.voice_active("c")
    now[0] = 61
    assert not store.voice_active("c") and store.voice_mode("c") == "simple"


@pytest.mark.parametrize("text, intent, expected", [
    ("what time is it", "time", "It's 9:05 AM."),
    ("what's the date", "date", "It's Tuesday, March 3, 2026."),
])
async def test_date_and_time_are_answered_from_the_local_clock(text, intent, expected):
    core, ha = await make_core(FakeJev({"intent": intent}), initial_state=None)
    ha.now = datetime(2026, 3, 3, 9, 5, tzinfo=ha.now.tzinfo)
    result = await core.handle(text, session_id="clock")
    assert str(result.outcome) == "answered" and result.reply == expected and not result.service_calls


def test_clock_reply_formats():
    assert render("Q_TIME", {"now": datetime(2026, 3, 3, 14, 0)}) == "It's 2:00 PM."
    assert render("Q_DATE", {"now": datetime(2026, 12, 25, 8, 0)}) == "It's Friday, December 25, 2026."


async def test_audio_bridge_contract_and_validation(bridge, monkeypatch):
    import base64
    client, core, _ = bridge
    audio = base64.b64encode(bytes(32000)).decode()
    assert (await client.post("/v1/conversation", json=payload(pcm16="AAAA"), headers=AUTH)).status == 400
    seen = []
    original = core.handle

    async def spy(text, **kwargs):
        seen.append(kwargs.pop("pcm16", None))
        return await original(text, **kwargs)

    monkeypatch.setattr(core, "handle", spy)
    async with TestClient(TestServer(create_app({"u1": UserRuntime(core)}, KEY, astra_audio=True))) as c:
        assert (await (await c.get("/v1/models", headers=AUTH)).json())["hermes_voice"] == "astra"
        for bad in ["", "!", "AAAA", 12]:
            assert (await c.post("/v1/conversation", json=payload(pcm16=bad), headers=AUTH)).status == 400
        for path in ["/v1/conversation", "/v1/conversation/stream"]:
            r = await c.post(path, json=payload(pcm16=audio), headers=AUTH)
            assert r.status == 200
            assert audio not in await r.text()
        assert seen == [audio, audio]
