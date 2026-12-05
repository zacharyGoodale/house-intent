"""Acceptance of host captures against production code, never the research oracle."""
import asyncio
import importlib.util
import json
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from aiohttp.test_utils import TestClient, TestServer

from house_intent.config import HermesSettings, LunaSettings
from house_intent.hermes import HermesClient, HermesWithLuna
from house_intent.hermes_streaming import HermesResponseStream
from house_intent.luna import LunaError, OpenAILuna
from house_intent.server import UserRuntime, create_app
from house_intent.streaming import ResponseStream, StreamError

ROOT = Path(__file__).parents[2]
CASES = json.loads((ROOT / "tests/fixtures/hermes/relaxed-hermes-fixtures.json").read_text())["cases"]
RUNS = json.loads((ROOT / "tests/fixtures/hermes/relaxed-hermes-live-2026-10-04.json").read_text())["runs"]
CONTEXT = dict(now=datetime.fromisoformat("2026-10-04T12:00:00-04:00"),
               speaker_area=None, previous_response_id=None)


def case(name):
    return deepcopy(next(c for c in CASES if c["name"] == name)["events"])


async def replay(events, decoder):
    for event in events:
        if event["type"] == "probe.cancel":
            raise asyncio.CancelledError
        await decoder.feed(deepcopy(event))
    if decoder.completed is None:
        raise StreamError("Stream ended without completion")


@pytest.mark.parametrize("run", RUNS, ids=lambda r: f'{r["case"]}-{r["run"]}')
async def test_actual_host_capture_emits_before_terminal_without_replay(run):
    chunks = []
    async def sink(text):
        chunks.append(text)
    decoder = HermesResponseStream(sink)
    events = run["events"]
    await replay_prefix(events[:-1], decoder)
    expected = "".join(e["delta"] for e in events if e["type"] == "response.output_text.delta")
    assert expected and "".join(chunks) == expected
    assert decoder.completed is None
    before = list(chunks)
    await decoder.feed(deepcopy(events[-1]))
    assert chunks == before  # no terminal resubmission to speech
    assert decoder.emitted == expected and decoder.completed["id"]


async def replay_prefix(events, decoder):
    for event in events:
        await decoder.feed(deepcopy(event))


@pytest.mark.parametrize("fixture", CASES, ids=lambda c: c["name"])
async def test_host_contract_fixtures_against_actual_decoder(fixture):
    chunks = []
    async def sink(text):
        chunks.append(text)
    decoder = HermesResponseStream(sink)
    expected = fixture["expected"]
    if fixture["name"] == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await replay(fixture["events"], decoder)
        assert decoder.completed is None
        return
    if expected["error"]:
        with pytest.raises(StreamError):
            await replay(fixture["events"], decoder)
        assert decoder.completed is None
        assert "".join(chunks) == expected["transcript"]
    else:
        await replay(fixture["events"], decoder)
        assert "".join(chunks) == decoder.emitted == expected["transcript"]
        assert decoder.completed is not None


@pytest.mark.parametrize("field,value", [("id", "different"), ("phase", "analysis"),
    ("role", "user"), ("type", "reasoning")])
async def test_explicit_terminal_identity_changes_fail_closed(field, value):
    events = case("missing_phase")
    events[-1]["response"]["output"][0][field] = value
    async def sink(text):
        pass
    with pytest.raises(StreamError):
        await replay(events, HermesResponseStream(sink))


@pytest.mark.parametrize("kind", ["delta", "done"])
async def test_text_event_cannot_claim_another_item(kind):
    events = case("missing_phase")
    event = next(e for e in events if e["type"] == "response.output_text." + kind)
    event["item_id"] = "different"
    async def sink(text):
        pass
    with pytest.raises(StreamError):
        await replay(events, HermesResponseStream(sink))


@pytest.mark.parametrize("mutation", ["part_type", "missing_part", "extra_terminal", "late_delta"])
async def test_content_lifecycle_and_terminal_coverage(mutation):
    events = case("missing_phase")
    terminal = events[-1]["response"]["output"]
    if mutation == "part_type":
        terminal[0]["content"][0]["type"] = "refusal"
    elif mutation == "missing_part":
        terminal[0]["content"] = []
    elif mutation == "extra_terminal":
        terminal.append(dict(id="unseen", type="message", role="assistant", content=[]))
    else:
        extra = deepcopy(events[1]); extra["sequence_number"] = 4
        events.insert(-1, extra); events[-1]["sequence_number"] = 5
    async def sink(text):
        pass
    with pytest.raises(StreamError):
        await replay(events, HermesResponseStream(sink))


@pytest.mark.parametrize("field,value", [("output_index", -1), ("output_index", 256),
    ("output_index", True), ("content_index", 64), ("content_index", "0")])
async def test_stream_indexes_remain_bounded(field, value):
    events = case("missing_phase"); events[1][field] = value
    async def sink(text):
        pass
    with pytest.raises(StreamError):
        await replay(events, HermesResponseStream(sink))


async def test_think_blocks_cannot_bypass_raw_text_budget():
    events = case("missing_phase")
    events[1]["delta"] = "<think>" + "x" * 4001 + "</think>"
    async def sink(text):
        raise AssertionError("oversized marked reasoning must not reach speech")
    with pytest.raises(StreamError):
        await replay(events, HermesResponseStream(sink))


def response_stream(events, requests):
    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
            text="".join("data: " + json.dumps(e) + "\n\n" for e in events))
    return httpx.MockTransport(respond)


def hermes(events, requests, *, relaxed=True):
    return HermesClient(HermesSettings(base_url="https://example.test/v1", relaxed_streaming=relaxed),
        LunaSettings(), transport=response_stream(events, requests))


async def test_relaxed_mode_is_opt_in_and_buffered_reply_stays_final_only(monkeypatch):
    monkeypatch.setenv("HERMES_API_KEY", "test-key")
    assert HermesSettings().relaxed_streaming is False
    chunks = []
    async def sink(text): chunks.append(text)
    events = case("separate_commentary")
    reply = await hermes(events, []).answer("hello", **CONTEXT, on_text=sink)
    assert reply.text == "".join(chunks) == "I will check. Water freezes."
    chunks.clear()
    reply = await hermes(events, [], relaxed=False).answer("hello", **CONTEXT, on_text=sink)
    assert reply.text == "".join(chunks) == "Water freezes."
    data = events[-1]["response"]
    client = HermesClient(HermesSettings(relaxed_streaming=True, base_url="https://example.test/v1"),
        LunaSettings(), transport=httpx.MockTransport(lambda _: httpx.Response(200, json=data)))
    assert (await client.answer("hello", **CONTEXT)).text == "Water freezes."


@pytest.mark.parametrize("name", ["failed", "truncated", "changed_terminal_text", "ambiguous_omitted_identity"])
async def test_accepted_relaxed_request_never_replays_to_luna(monkeypatch, name):
    monkeypatch.setenv("HERMES_API_KEY", "test-key")
    requests = []
    class Fallback:
        async def answer(self, *args, **kwargs):
            raise AssertionError("accepted Hermes turn must not be replayed")
    async def sink(text): pass
    with pytest.raises(LunaError) as failure:
        await HermesWithLuna(hermes(case(name), requests), Fallback()).answer("hello", **CONTEXT, on_text=sink)
    assert failure.value.retry_safe is False
    assert len(requests) == 1


async def test_sink_cancellation_does_not_replay_and_next_turn_has_fresh_cleaner(monkeypatch):
    monkeypatch.setenv("HERMES_API_KEY", "test-key")
    requests = []
    class Fallback:
        async def answer(self, *args, **kwargs): raise AssertionError("must not replay")
    async def cancel(text): raise asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await HermesWithLuna(hermes(case("unclosed_think"), requests), Fallback()).answer("hello", **CONTEXT, on_text=cancel)
    chunks = []
    async def sink(text): chunks.append(text)
    reply = await hermes(case("fresh_turn_after_cancel"), []).answer("hello", **CONTEXT, on_text=sink)
    assert reply.text == "".join(chunks) == "Next turn works."
    assert len(requests) == 1


async def test_luna_remains_strict_when_hermes_policy_exists():
    class Event:
        def __init__(self, data): self.data = data
        def model_dump(self): return self.data
    class Stream:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        def __aiter__(self): return self.events()
        async def events(self):
            for event in case("separate_commentary"): yield Event(event)
    class SDK:
        def __init__(self): self.responses = self
        def with_options(self, **kwargs): return self
        async def create(self, **kwargs): return Stream()
    chunks = []
    async def sink(text): chunks.append(text)
    reply = await OpenAILuna(LunaSettings(), client=SDK()).answer("hello", **CONTEXT, on_text=sink)
    assert reply.text == "".join(chunks) == "Water freezes."


@pytest.mark.parametrize("name", ["separate_commentary", "split_think", "unclosed_think", "interleaved_reordered"])
async def test_real_bridge_and_ha_transport_keep_exact_spoken_transcript(monkeypatch, name):
    monkeypatch.setenv("HERMES_API_KEY", "test-key")
    provider = hermes(case(name), [])
    class Core:
        async def handle(self, text, *, on_text, **kwargs):
            reply = await provider.answer(text, **CONTEXT, on_text=on_text)
            return SimpleNamespace(request_id="test", outcome="answered", response_mode="speech", reply=reply.text)
    spec = importlib.util.spec_from_file_location("contract_voice_client", ROOT / "custom_components/house_intent/client.py")
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    key = "k" * 32
    async with TestClient(TestServer(create_app({"u": UserRuntime(Core())}, key))) as http:
        remote = module.VoiceClient(http.session, "https://example.test", key)
        # Only the loopback fixture uses HTTP; production TLS validation above is intact.
        remote.url = str(http.make_url("")).rstrip("/"); remote.supports_streaming = True
        frames = [f async for f in remote.converse_stream(dict(text="hello", user_id="u", conversation_id="c"))]
    transcript = "".join(f["text"] for f in frames if f["type"] == "text")
    assert frames[-1]["type"] == "result"
    assert frames[-1]["result"]["reply"] == transcript
    assert transcript == next(c["expected"]["transcript"] for c in CASES if c["name"] == name)


def source_trim_events():
    """Synthetic payload follows frozen deployed _trim_tool_items/_cap_text rules.

    Payloads are entirely canned. The host's redacted fixtures omitted these fields,
    so they cannot prove that the provider's actual terminal trimming is accepted.
    """
    events = case("legacy_text_delayed_tool")
    arguments = {key: key[0] * 501 for key in ("content", "query", "pattern", "old_string", "new_string")}
    arguments.update(untouched="retain me", limit=7)
    raw_output = "CANNED-TOOL-OUTPUT:" + "x" * 1100
    for event in events:
        item = event.get("item", {})
        if item.get("type") == "function_call":
            item.update(name="canned_lookup", arguments=json.dumps(arguments, separators=(",", ":")))
        elif item.get("type") == "function_call_output":
            item["output"] = [{"type": "input_text", "text": raw_output},
                              {"type": "input_text", "text": "second canned part"}]
    terminal_call, terminal_output, _ = events[-1]["response"]["output"]
    terminal_call.update(name="canned_lookup", arguments=json.dumps({
        **arguments, **{key: "[501 chars — truncated for response.completed]"
                       for key in ("content", "query", "pattern", "old_string", "new_string")}}))
    terminal_output["output"] = [{"type": "input_text", "text": raw_output[:500]
                                 + f"...[{len(raw_output) - 500} more chars]"}]
    return events


async def test_exact_deployed_tool_payload_trimming_is_compatible_and_never_spoken():
    chunks = []
    async def sink(text): chunks.append(text)
    decoder = HermesResponseStream(sink)
    await replay(source_trim_events(), decoder)
    assert "".join(chunks) == "I will check. The canned value is seven."
    assert "CANNED-TOOL-OUTPUT" not in decoder.emitted


@pytest.mark.parametrize("mutation", ["name", "call_id", "argument", "output", "trim_marker", "other_large_key"])
async def test_tool_compatibility_never_accepts_unrelated_payload_changes(mutation):
    events = source_trim_events()
    call, output, _ = events[-1]["response"]["output"]
    if mutation == "name": call["name"] = "another_tool"
    elif mutation == "call_id": call["call_id"] = "another_call"
    elif mutation in {"argument", "other_large_key"}:
        args = json.loads(call["arguments"])
        args["untouched"] = "changed" if mutation == "argument" else "z" * 501
        call["arguments"] = json.dumps(args)
    elif mutation == "output": output["output"][0]["text"] = "Unrelated tool output."
    else: output["output"][0]["text"] = output["output"][0]["text"].replace(" more chars]", " different chars]")
    async def sink(text): pass
    with pytest.raises(StreamError):
        await replay(events, HermesResponseStream(sink))


@pytest.mark.parametrize("event_name,payload,accepted", [
    ("hermes.status", {"kind": "provider_wait", "text": "synthetic wait"}, True),
    (None, {"kind": "provider_wait", "text": "synthetic wait"}, False),
    ("hermes.status", {"kind": "provider_wait", "text": 123}, False),
    ("hermes.status", {"kind": "provider_wait"}, False),
    ("hermes.status", {"kind": "provider_wait", "text": "synthetic wait", "delta": "must not speak"}, False),
])
async def test_real_named_hermes_status_frame_is_transport_scoped_and_never_spoken(
        monkeypatch, event_name, payload, accepted):
    monkeypatch.setenv("HERMES_API_KEY", "test-key")
    events = case("missing_phase")
    # Source-exact lifecycle notice emitted without JSON type or sequence_number.
    # Split an ordinary answer into two deltas to prove status does not disrupt it.
    events[1]["delta"] = "Water "
    second = deepcopy(events[1]); second["delta"] = "freezes."
    events.insert(2, second)
    for sequence, event in enumerate(events): event["sequence_number"] = sequence
    frames = ["data: " + json.dumps(event) + "\n\n" for event in events]
    status = ("event: " + event_name + "\n" if event_name else "") + "data: " + json.dumps(payload) + "\n\n"
    frames.insert(2, status)
    requests = []
    def respond(request):
        requests.append(request)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text="".join(frames))
    provider = HermesClient(HermesSettings(base_url="https://example.test/v1", relaxed_streaming=True),
        LunaSettings(), transport=httpx.MockTransport(respond))
    class Fallback:
        async def answer(self, *args, **kwargs):
            raise AssertionError("accepted request must never replay on a status error")
    chunks = []
    async def sink(text): chunks.append(text)
    client = HermesWithLuna(provider, Fallback())
    if accepted:
        reply = await client.answer("hello", **CONTEXT, on_text=sink)
        assert reply.text == "".join(chunks) == "Water freezes."
    else:
        with pytest.raises(LunaError) as failure:
            await client.answer("hello", **CONTEXT, on_text=sink)
        assert failure.value.retry_safe is False
        assert "".join(chunks) == "Water "
    assert len(requests) == 1
    assert "synthetic wait" not in "".join(chunks)
