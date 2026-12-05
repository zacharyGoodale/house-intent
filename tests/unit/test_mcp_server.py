"""Offline MCP endpoint tests over real HTTP with a recording Core stub."""
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer
from house_intent.catalog import Catalog
from house_intent.config import load_settings
from house_intent.ha.stub import StubHA
from house_intent.mcp_server import TOOLS, create_mcp_app
from house_intent.server import UserRuntime

KEY_A = "mcp-key-first-user-" * 2
KEY_B = "mcp-key-second-user-" * 2


INVENTORY = {"rooms": [{"name": "Den", "devices": [
    {"name": "Lamp", "kind": "light", "controllable": True, "aliases": ["reading light"]},
    {"name": "Smoke Alarm", "kind": "smoke detector", "controllable": False}]}],
    "modes": ["Movie"], "lists": ["Groceries"]}


class CoreStub:
    def __init__(self, reply="Done.", outcome="executed"):
        self.calls, self.reply, self.outcome = [], reply, outcome
        self.catalog = SimpleNamespace(inventory=lambda: INVENTORY)

    async def handle(self, text, **kwargs):
        self.calls.append((text, kwargs))
        return SimpleNamespace(request_id="req", outcome=self.outcome, response_mode="speech", reply=self.reply)


@pytest.fixture
async def mcp():
    users = {"a": UserRuntime(CoreStub(), "riley"), "b": UserRuntime(CoreStub(reply=""))}
    client = TestClient(TestServer(create_mcp_app({KEY_A: users["a"], KEY_B: users["b"]})))
    await client.start_server()
    yield client, users
    await client.close()


def rpc(method, params=None, msg_id=1):
    msg = {"jsonrpc": "2.0", "method": method, "id": msg_id}
    if params is not None:
        msg["params"] = params
    return msg


def auth(key=KEY_A, **extra):
    return {"Authorization": "Bearer " + key, **extra}


def call(text):
    return rpc("tools/call", {"name": "ask_house", "arguments": {"text": text}})


async def test_rejects_missing_wrong_key_browser_origin_and_get(mcp):
    client, users = mcp
    assert (await client.post("/mcp", json=rpc("tools/list"))).status == 401
    assert (await client.post("/mcp", json=rpc("tools/list"), headers=auth("x" * 40))).status == 401
    assert (await client.post("/mcp", json=call("hi"), headers=auth(Origin="https://evil.test"))).status == 403
    assert (await client.get("/mcp", headers=auth())).status == 405
    assert not users["a"].core.calls


async def test_handshake_and_tool_listing(mcp):
    client, _ = mcp
    r = await client.post("/mcp", json=rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                         "clientInfo": {"name": "t", "version": "1"}}),
                          headers=auth())
    body = await r.json()
    assert body["result"]["protocolVersion"] == "2025-06-18"
    assert body["result"]["capabilities"] == {"tools": {"listChanged": False}}
    assert r.headers["Mcp-Session-Id"]
    old = await (await client.post("/mcp", json=rpc("initialize", {"protocolVersion": "1999-01-01"}),
                                   headers=auth())).json()
    assert old["result"]["protocolVersion"] == "2025-11-25"
    note = await client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=auth())
    assert note.status == 202
    tools = await (await client.post("/mcp", json=rpc("tools/list"), headers=auth())).json()
    assert [t["name"] for t in tools["result"]["tools"]] == ["ask_house", "list_devices"]
    assert tools["result"]["tools"] == list(TOOLS)
    assert (await (await client.post("/mcp", json=rpc("ping"), headers=auth())).json())["result"] == {}
    assert (await (await client.post("/mcp", json=rpc("nope"), headers=auth())).json())["error"]["code"] == -32601


async def test_key_selects_user_and_session_carries_confirmation(mcp):
    client, users = mcp
    r = await client.post("/mcp", json=call("unlock the front door"), headers=auth(**{"Mcp-Session-Id": "s1"}))
    result = (await r.json())["result"]
    assert result["content"] == [{"type": "text", "text": "Done."}]
    assert result["isError"] is False and result["structuredContent"]["outcome"] == "executed"
    await client.post("/mcp", json=call("yes"), headers=auth(**{"Mcp-Session-Id": "s1"}))
    assert users["a"].core.calls == [
        ("unlock the front door", {"speaker_area": None, "session_id": "mcp:s1", "person": "riley"}),
        ("yes", {"speaker_area": None, "session_id": "mcp:s1", "person": "riley"}),
    ]
    # Second key reaches only the second user; empty executed reply gets a fallback.
    r = await client.post("/mcp", json=call("lights off"), headers=auth(KEY_B))
    assert (await r.json())["result"]["content"][0]["text"] == "Done."
    assert users["b"].core.calls[0][1] == {"speaker_area": None, "session_id": "mcp:default", "person": None}
    assert len(users["a"].core.calls) == 2


async def test_invalid_calls_and_busy_never_execute(mcp):
    client, users = mcp
    bad_tool = rpc("tools/call", {"name": "ha_call_service", "arguments": {"text": "x"}})
    assert (await (await client.post("/mcp", json=bad_tool, headers=auth())).json())["error"]["code"] == -32602
    for text in ("", "   ", "x" * 4001):
        assert (await (await client.post("/mcp", json=call(text), headers=auth())).json())["result"]["isError"]
    assert (await client.post("/mcp", json=[call("hi")], headers=auth())).status == 400
    assert (await client.post("/mcp", data=b"{", headers=auth())).status == 400
    await users["a"].gate.acquire()
    try:
        assert (await (await client.post("/mcp", json=call("hi"), headers=auth())).json())["result"]["isError"]
    finally:
        users["a"].gate.release()
    assert not users["a"].core.calls


async def test_list_devices_is_read_only_inventory(mcp):
    client, users = mcp
    r = await client.post("/mcp", json=rpc("tools/call", {"name": "list_devices", "arguments": {}}), headers=auth())
    result = (await r.json())["result"]
    assert result["isError"] is False and result["structuredContent"] == INVENTORY
    assert result["content"][0]["text"] == ("Den:\n  - Lamp [light] (also: reading light)\n"
                                            "  - Smoke Alarm [smoke detector, ask only]\n"
                                            "Modes and scenes: Movie\nLists: Groceries")
    assert not users["a"].core.calls  # never routed through Core.handle / Jev


async def test_inventory_from_demo_home_has_no_entity_ids():
    ha = StubHA.default()
    settings = load_settings()
    cat = Catalog.build(await ha.get_registry(), await ha.get_states(), settings.scope, settings.safety)
    inv = cat.inventory()
    devices = [d for room in inv["rooms"] for d in room["devices"]]
    assert inv["rooms"] and devices
    assert len(devices) == len(set(cat.entities) - set(cat.scene_options) - set(cat.todo_lists))
    assert not any("." in d["name"] and d["name"] in cat.entities for d in devices)
    assert all(set(d) <= {"name", "kind", "controllable", "aliases"} for d in devices)
    room_names = [r["name"] for r in inv["rooms"]]
    assert room_names[-1] == "No room" or "No room" not in room_names


def test_short_keys_rejected():
    with pytest.raises(ValueError):
        create_mcp_app({"short": object()})
    with pytest.raises(ValueError):
        create_mcp_app({})
