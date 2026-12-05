"""Tests for the interactive visual routing dashboard API and real Core + StubHA integration."""

from __future__ import annotations

import pytest
from aiohttp.test_utils import TestClient, TestServer

from house_intent.dashboard.server import create_dashboard_app


@pytest.fixture
async def client():
    app = await create_dashboard_app(prefer_live_jev=False)
    async with TestClient(TestServer(app)) as cli:
        yield cli


async def test_static_and_bootstrap(client: TestClient) -> None:
    resp = await client.get("/")
    assert resp.status == 200
    html = await resp.text()
    assert "House Intent" in html
    assert "pipeline-svg" in html
    assert "floorplan-svg" in html

    for asset in ("styles.css", "app.js", "pipeline-graph.js", "floorplan.js"):
        r = await client.get(f"/static/{asset}")
        assert r.status == 200

    boot = await client.get("/api/bootstrap")
    assert boot.status == 200
    data = await boot.json()
    assert data["home"]["counts"]["in_scope"] > 50
    assert len(data["home"]["areas"]) >= 5
    assert len(data["home"]["scenarios"]) >= 8


async def test_route_lighting_split_and_state_diff(client: TestClient) -> None:
    resp = await client.post("/api/route", json={
        "text": "Dim the living room lights to 30%",
        "area": "living_room",
        "person": "riley",
    })
    assert resp.status == 200
    data = await resp.json()
    trace = data["trace"]
    assert trace["result"]["outcome"] == "executed"
    assert trace["result"]["response_mode"] == "chime_success"
    assert len(trace["result"]["service_calls"]) >= 1
    assert len(trace["state_diff"]) >= 5
    # Verify real StubHA brightness mutation (~30% -> 76)
    alder = next(d for d in trace["state_diff"] if d["entity_id"] == "light.alder")
    assert alder["after"]["state"] == "on"
    assert 70 <= alder["after"]["attributes"]["brightness"] <= 82


async def test_route_layer1_lock_refusal_zero_tokens(client: TestClient) -> None:
    resp = await client.post("/api/route", json={
        "text": "Unlock the front door",
        "area": "living_room",
        "person": "riley",
    })
    assert resp.status == 200
    trace = (await resp.json())["trace"]
    assert trace["result"]["outcome"] == "refused"
    assert trace["result"]["debug"]["route"] == "pre_gate/lock"
    assert trace["result"]["debug"]["jev"] == []
    assert trace["state_diff"] == []
    assert trace["safety_audit"]["layers"][0]["status"] == "blocked"


async def test_route_readonly_lock_query_allowed(client: TestClient) -> None:
    resp = await client.post("/api/route", json={
        "text": "Is the front door locked?",
        "area": "living_room",
        "person": "riley",
    })
    assert resp.status == 200
    trace = (await resp.json())["trace"]
    assert trace["result"]["outcome"] == "answered"
    assert "locked" in trace["result"]["reply"].lower()
    assert trace["state_diff"] == []


async def test_route_high_stakes_confirm_two_turn_and_policy_override(client: TestClient) -> None:
    # Turn 1: triggers high-stakes confirmation
    r1 = await client.post("/api/route", json={
        "text": "Turn on the espresso machine",
        "area": "kitchen",
        "person": "riley",
    })
    d1 = await r1.json()
    assert d1["trace"]["result"]["outcome"] == "clarify"
    assert d1["home"]["session"]["pending"] is not None
    assert d1["home"]["session"]["pending"]["kind"] == "confirm"

    # Turn 2: confirm -> executes and mutates switch.demo_coffee_maker
    r2 = await client.post("/api/route", json={
        "text": "yes",
        "area": "kitchen",
        "person": "riley",
    })
    d2 = await r2.json()
    assert d2["trace"]["result"]["outcome"] == "executed"
    assert any(diff["entity_id"] == "switch.demo_coffee_maker" and diff["after"]["state"] == "on"
               for diff in d2["trace"]["state_diff"])

    # Reset and lower high_stakes_act to 0.75 -> executes in 1 turn without confirm
    await client.post("/api/reset")
    r3 = await client.post("/api/route", json={
        "text": "Turn on the espresso machine",
        "area": "kitchen",
        "person": "riley",
        "policy": {"high_stakes_act": 0.75},
    })
    d3 = await r3.json()
    assert d3["trace"]["result"]["outcome"] == "executed"


async def test_route_ambiguous_clarify_calendar_cover_and_luna(client: TestClient) -> None:
    # Ambiguous lamp -> clarify pick
    r_amb = await client.post("/api/route", json={"text": "Turn on the lamp", "area": "living_room", "person": "riley"})
    d_amb = await r_amb.json()
    assert d_amb["trace"]["result"]["outcome"] == "clarify"
    assert d_amb["home"]["session"]["pending"]["kind"] == "pick"

    # Follow-up pick -> executed
    r_pick = await client.post("/api/route", json={"text": "the first one", "area": "living_room", "person": "riley"})
    assert (await r_pick.json())["trace"]["result"]["outcome"] == "executed"

    # Private calendar read
    r_cal = await client.post("/api/route", json={"text": "What's on my calendar today?", "area": "living_room", "person": "riley"})
    d_cal = await r_cal.json()
    assert d_cal["trace"]["result"]["outcome"] == "answered"
    assert any(r["domain"] == "calendar" for r in d_cal["trace"]["result"]["debug"]["reads"])

    # Open bedroom shades
    r_cov = await client.post("/api/route", json={"text": "Open the bedroom shades", "area": "bedroom", "person": "riley"})
    d_cov = await r_cov.json()
    assert d_cov["trace"]["result"]["outcome"] == "executed"
    assert any(diff["entity_id"] == "cover.bedroom_shade" and diff["after"]["state"] == "open"
               for diff in d_cov["trace"]["state_diff"])

    # Open-ended -> Luna fallback
    r_llm = await client.post("/api/route", json={"text": "Why do stars twinkle?", "area": "living_room", "person": "riley"})
    d_llm = await r_llm.json()
    assert d_llm["trace"]["result"]["outcome"] == "answered"
    assert d_llm["trace"]["result"]["debug"]["luna"] is not None
    assert d_llm["trace"]["state_diff"] == []


async def test_safety_probe_endpoint(client: TestClient) -> None:
    resp = await client.post("/api/safety-probe", json={
        "utterance": "Unlock the front door",
        "domain": "lock",
        "service": "unlock",
        "entity_id": "lock.entry_lock",
    })
    assert resp.status == 200
    data = await resp.json()
    assert data["pre_gate"]["blocked"] is True
    assert data["call_guard"]["allowed"] is False
    assert data["call_guard"]["denylist_hit"] is True

    # Test banned `kelvin` key detection
    resp2 = await client.post("/api/safety-probe", json={
        "utterance": "Set lights to 2700k",
        "domain": "light",
        "service": "turn_on",
        "entity_id": "light.alder",
        "data": {"kelvin": 2700},
    })
    d2 = await resp2.json()
    assert d2["pre_gate"]["blocked"] is False
    assert d2["call_guard"]["allowed"] is False
    assert "kelvin" in d2["call_guard"]["problem"]
