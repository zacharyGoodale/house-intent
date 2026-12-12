from datetime import datetime
import json
from pathlib import Path

import httpx
import pytest

from house_intent.cli import build_parser
from house_intent.config import HermesSettings, LunaSettings, load_settings
from house_intent.hermes import HermesClient, HermesWithLuna, build_hermes_instructions, make_fallback
from house_intent.luna import LunaError, LunaProfile, NullLuna
from tests.fakes import FakeLuna

NOW = datetime.fromisoformat("2037-10-03T12:00:00-04:00")
CONTEXT = dict(now=NOW, speaker_area="Den", home="Can control lights.",
               profile=LunaProfile(memory="Household fact. ", speaker="Personal fact. "))


@pytest.mark.parametrize("relaxed", [False, True])
async def test_hermes_sends_context_auth_and_chain_and_only_returns_final(monkeypatch, relaxed):
    monkeypatch.setenv("HERMES_API_KEY", "test-private-key")
    requests = []

    def respond(request):
        import json
        requests.append(json.loads(request.content))
        assert request.headers["Authorization"] == "Bearer test-private-key"
        return httpx.Response(200, json={"id": "resp_hermes", "status": "completed", "output": [
            {"type": "message", "role": "assistant", "phase": "commentary",
             "content": [{"type": "output_text", "text": "Searching..."}]},
            {"type": "function_call", "name": "search"},
            {"type": "message", "role": "assistant",
             "content": [{"type": "output_text", "text": "Final answer."}]},
        ], "usage": {"input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 40},
            "runtime": {"model": "actual-model"}})

    client = HermesClient(HermesSettings(base_url="https://example.test/v1", input_per_m=1,
                                       cached_per_m=0.1, output_per_m=2, relaxed_streaming=relaxed), LunaSettings(),
                          transport=httpx.MockTransport(respond))
    reply = await client.answer("Question", previous_response_id="previous", **CONTEXT)
    assert reply.text == "Final answer."
    assert reply.model == "hermes/actual-model"
    assert reply.cost_usd == pytest.approx(0.000084)
    assert requests[0]["previous_response_id"] == "previous"
    assert "reasoning" not in requests[0]  # use Hermes' configured default
    for expected in ("Household fact.", "Personal fact.", "Den", "2037-10-03 12:00", "Can control lights."):
        assert expected in requests[0]["instructions"]


@pytest.mark.parametrize("status,body", [(401, {}), (200, {"status": "failed"}),
                                         (200, {"output": []})])
async def test_hermes_failures_are_redacted(monkeypatch, status, body):
    monkeypatch.setenv("HERMES_API_KEY", "test-private-key")
    client = HermesClient(HermesSettings(base_url="https://example.test/v1"), LunaSettings(),
                          transport=httpx.MockTransport(lambda _: httpx.Response(status, json=body)))
    with pytest.raises(LunaError) as err:
        await client.answer("Question", previous_response_id=None, **CONTEXT)
    assert "test-private-key" not in str(err.value)


async def test_failover_keeps_backend_chains_and_conversations_separate():
    hermes, luna = FakeLuna("Hermes answer"), FakeLuna("Luna answer")
    client = HermesWithLuna(hermes, luna)
    first = await client.answer("First", previous_response_id=None, **CONTEXT)
    hermes.error = True
    second = await client.answer("Follow-up", previous_response_id=first.response_id, **CONTEXT)
    assert second.text == "Luna answer"
    assert second.fallback_error == "luna down"
    assert luna.calls[-1]["previous_response_id"] is None
    third = await client.answer("Again", previous_response_id=second.response_id, **CONTEXT)
    assert luna.calls[-1]["previous_response_id"] == "resp_1"
    hermes.error = False
    await client.answer("Recovered", previous_response_id=third.response_id, **CONTEXT)
    assert hermes.calls[-1]["previous_response_id"] == "resp_1"
    await client.answer("Other conversation", previous_response_id=None, **CONTEXT)
    assert hermes.calls[-1]["previous_response_id"] is None


def test_backend_flags_and_disabled_mode():
    for command in (["tui"], ["ask", "hello"]):
        assert build_parser().parse_args(command).fallback == "hermes"
        assert build_parser().parse_args([*command, "--fallback", "luna"]).fallback == "luna"
    assert isinstance(make_fallback(load_settings(), "hermes", True), NullLuna)


async def test_both_backends_down():
    client = HermesWithLuna(FakeLuna(error=True), FakeLuna(error=True))
    with pytest.raises(LunaError, match="both unavailable"):
        await client.answer("Hello", previous_response_id=None, **CONTEXT)


def test_hermes_prompt_leaves_behavior_to_soul():
    text = build_hermes_instructions(NOW, "Den", LunaSettings(persona="CUSTOM LUNA PERSONA"),
                                     None, LunaProfile())
    assert text.startswith("Reply briefly in plain text suitable for speech.")
    assert "Never include links, URLs, source citations or markdown" in text
    assert "ask before replacing it" in text
    assert "CUSTOM LUNA PERSONA" not in text
    assert "cannot" not in text
    assert "Do not" not in text


def test_agent_request_budget_is_separate_from_conversation_idle_window():
    # Tool-using turns may take minutes; silence after the reply still expires in 30s.
    for settings in (HermesSettings(), load_settings().hermes):
        assert settings.timeout_s == 300
        assert settings.conversation_idle_s == 30


async def test_slow_tool_turn_finishes_with_extended_request_budget(monkeypatch):
    import asyncio
    from dataclasses import replace

    monkeypatch.setenv("HERMES_API_KEY", "test-private-key")

    async def respond(request):
        await asyncio.sleep(0.03)
        return httpx.Response(200, json={"status": "completed", "output": [
            {"type": "message", "role": "assistant", "content": [
                {"type": "output_text", "text": "Finished."}]}]})

    client = HermesClient(HermesSettings(base_url="https://example.test/v1", timeout_s=0.01),
                          LunaSettings(), transport=httpx.MockTransport(respond))
    with pytest.raises(LunaError, match="TimeoutError"):
        await client.answer("Slow tool task", previous_response_id=None, **CONTEXT)
    client.settings = replace(client.settings, timeout_s=0.1)
    reply = await client.answer("Slow tool task", previous_response_id=None, **CONTEXT)
    assert reply.text == "Finished."


def _stream_fixture(name):
    path = Path(__file__).resolve().parents[2] / "tests/fixtures/hermes/relaxed-hermes-fixtures.json"
    case = next(case for case in json.loads(path.read_text())["cases"] if case["name"] == name)
    return case["events"], case["expected"]["transcript"]


class _CapturedEvents(httpx.AsyncByteStream):
    def __init__(self, events, before_completion):
        self.events = events
        self.before_completion = before_completion

    async def __aiter__(self):
        for event in self.events:
            if event["type"] == "response.completed":
                self.before_completion()
            yield ("data: " + json.dumps(event) + "\n\n").encode()


@pytest.mark.parametrize("case", ["missing_phase", "commentary_tool_answer", "split_think", "unclosed_think"])
async def test_relaxed_hermes_stream_returns_exact_spoken_transcript_and_metadata(monkeypatch, case):
    monkeypatch.setenv("HERMES_API_KEY", "test-private-key")
    events, expected = _stream_fixture(case)
    response = events[-1]["response"]
    response.update(id="original_response", model="actual-model",
                    usage={"input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 40})
    emitted = []
    observed = []
    requests = []

    async def sink(text):
        emitted.append(text)

    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              stream=_CapturedEvents(events, lambda: observed.append("".join(emitted))))

    client = HermesClient(HermesSettings(base_url="https://example.test/v1", relaxed_streaming=True,
                                       input_per_m=1, cached_per_m=0.1, output_per_m=2), LunaSettings(),
                          transport=httpx.MockTransport(respond))
    reply = await client.answer("Synthetic question", previous_response_id="previous", on_text=sink, **CONTEXT)
    assert observed == [expected]  # already delivered before upstream completes
    assert reply.text == "".join(emitted) == expected
    assert reply.response_id == "original_response"
    assert reply.model == "hermes/actual-model"
    assert (reply.input_tokens, reply.output_tokens, reply.cached_tokens) == (100, 10, 40)
    assert reply.cost_usd == pytest.approx(0.000084)
    assert requests[0]["stream"] is True
    assert requests[0]["previous_response_id"] == "previous"


async def test_default_hermes_stream_keeps_strict_phase_gate(monkeypatch):
    monkeypatch.setenv("HERMES_API_KEY", "test-private-key")
    events, expected = _stream_fixture("missing_phase")
    emitted, observed = [], []

    async def sink(text):
        emitted.append(text)

    client = HermesClient(HermesSettings(base_url="https://example.test/v1"), LunaSettings(),
                          transport=httpx.MockTransport(lambda _: httpx.Response(
                              200, headers={"content-type": "text/event-stream"},
                              stream=_CapturedEvents(events, lambda: observed.append("".join(emitted))))))
    reply = await client.answer("Synthetic question", previous_response_id=None, on_text=sink, **CONTEXT)
    assert observed == [""]
    assert reply.text == "".join(emitted) == expected


@pytest.mark.parametrize("case", ["failed", "truncated", "changed_terminal_text"])
async def test_relaxed_accepted_failure_never_replays_on_luna(monkeypatch, case):
    monkeypatch.setenv("HERMES_API_KEY", "test-private-key")
    events, _ = _stream_fixture(case)
    emitted = []

    async def sink(text):
        emitted.append(text)

    class Fallback:
        async def answer(self, *args, **kwargs):
            raise AssertionError("accepted stream must not be replayed")

    hermes = HermesClient(HermesSettings(base_url="https://example.test/v1", relaxed_streaming=True),
                          LunaSettings(), transport=httpx.MockTransport(lambda _: httpx.Response(
                              200, headers={"content-type": "text/event-stream"},
                              stream=_CapturedEvents(events, lambda: None))))
    with pytest.raises(LunaError) as error:
        await HermesWithLuna(hermes, Fallback()).answer("Synthetic question", previous_response_id=None,
                                                      on_text=sink, **CONTEXT)
    assert emitted  # failure occurs after speech has begun
    assert error.value.retry_safe is False
    assert "test-private-key" not in str(error.value)


async def test_accepted_stream_sink_http_error_cannot_trigger_failover(monkeypatch):
    monkeypatch.setenv("HERMES_API_KEY", "test-private-key")
    events, _ = _stream_fixture("strict_final")

    async def sink(text):
        request = httpx.Request("POST", "https://example.test/downstream")
        raise httpx.HTTPStatusError("downstream unauthorized", request=request,
                                    response=httpx.Response(401, request=request))

    class Fallback:
        async def answer(self, *args, **kwargs):
            raise AssertionError("accepted stream must not be replayed")

    hermes = HermesClient(HermesSettings(base_url="https://example.test/v1"), LunaSettings(),
                          transport=httpx.MockTransport(lambda _: httpx.Response(
                              200, headers={"content-type": "text/event-stream"},
                              stream=_CapturedEvents(events, lambda: None))))
    with pytest.raises(LunaError) as error:
        await HermesWithLuna(hermes, Fallback()).answer("Synthetic question", previous_response_id=None,
                                                      on_text=sink, **CONTEXT)
    assert error.value.retry_safe is False


async def test_relaxed_whitespace_only_transcript_is_not_a_successful_answer(monkeypatch):
    monkeypatch.setenv("HERMES_API_KEY", "test-private-key")
    events, _ = _stream_fixture("missing_phase")
    for event in events:
        if event["type"] == "response.output_text.delta":
            event["delta"] = " \n "
        elif event["type"] == "response.output_text.done":
            event["text"] = " \n "
        elif event["type"] == "response.output_item.done":
            event["item"]["content"][0]["text"] = " \n "
        elif event["type"] == "response.completed":
            event["response"]["output"][0]["content"][0]["text"] = " \n "

    async def sink(text):
        pass

    client = HermesClient(HermesSettings(base_url="https://example.test/v1", relaxed_streaming=True),
                          LunaSettings(), transport=httpx.MockTransport(lambda _: httpx.Response(
                              200, headers={"content-type": "text/event-stream"},
                              stream=_CapturedEvents(events, lambda: None))))
    with pytest.raises(LunaError, match="invalid or empty answer") as error:
        await client.answer("Synthetic question", previous_response_id=None, on_text=sink, **CONTEXT)
    assert error.value.retry_safe is False


async def test_astra_wire_audio_stays_out_of_history(monkeypatch):
    import base64
    import io
    import runpy
    import wave
    from types import SimpleNamespace

    adapter = runpy.run_path(str(Path(__file__).parents[2] / "deploy/hermes/voice.py"))
    monkeypatch.setenv("HERMES_API_KEY", "test")
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"id": "r1", "output": [
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Hello."}]}]})

    settings = HermesSettings(base_url="https://example.test/v1", voice_mode="astra")
    client = HermesClient(settings, LunaSettings(), transport=httpx.MockTransport(respond))
    pcm = bytes(range(256)) * 100
    await client.answer("Hi", pcm16=base64.b64encode(pcm).decode(), previous_response_id=None, **CONTEXT)
    await client.answer("Again", previous_response_id="r1", **CONTEXT)
    assert requests[1]["input"] == "Again" and requests[1]["model"] == settings.model
    text, audio = adapter["decode_voice"](requests[0])
    assert text == "Hi"
    with wave.open(io.BytesIO(base64.b64decode(audio.split(",")[1]))) as f:
        assert f.getparams()[:3] == (1, 2, 16000)
        assert f.readframes(f.getnframes()) == pcm
    agent = SimpleNamespace(house_audio=audio, provider="openai-codex", _is_codex_backend=lambda: True)
    history = [{"role": "user", "content": "before"}, {"role": "user", "content": text}]
    data = {"input": history, "model": requests[0]["model"], **requests[0]["model_options"]}
    adapter["attach_voice"](agent, data)
    assert data["input"][1]["content"][-1]["audio_url"] == audio
    assert data["input"][0] == history[0] and history[1]["content"] == "Hi"
    data["model"] = "gpt-6-luna"
    with pytest.raises(ValueError):
        adapter["attach_voice"](agent, data)
