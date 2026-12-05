import asyncio
import json
from datetime import datetime

import httpx
import pytest
from aiohttp.test_utils import TestClient, TestServer
from types import SimpleNamespace

from house_intent.streaming import ResponseStream, StreamError, sse_events
from house_intent.hermes import HermesClient, HermesWithLuna
from house_intent.config import HermesSettings, LunaSettings
from house_intent.luna import LunaError
from house_intent.server import create_app, UserRuntime


def item(phase=None, text="Hello world."):
    return {"id": "m1", "type": "message", "role": "assistant", "phase": phase,
            "content": [{"type": "output_text", "text": text}]}


def events(phase=None):
    return [{"type": "response.output_item.added", "output_index": 0, "item": item(phase)},
            {"type": "response.output_text.delta", "output_index": 0, "item_id": "m1", "delta": "Hello "},
            {"type": "response.output_text.delta", "output_index": 0, "item_id": "m1", "delta": "world."},
            {"type": "response.completed", "response": {"status": "completed", "id": "r1",
             "output": [item(phase)]}}]


async def test_unknown_waits_final_streams_and_terminal_is_not_repeated():
    for phase in (None, "final_answer"):
        texts = []
        async def sink(text): texts.append(text)
        decoder = ResponseStream(sink)
        for e in events(phase)[:-1]: await decoder.feed(e)
        assert texts == (["Hello ", "world."] if phase else [])
        await decoder.feed(events(phase)[-1])
        assert "".join(texts) == "Hello world."


@pytest.mark.parametrize("phase,role,kind", [("commentary", "assistant", "message"),
    (None, "assistant", "message"), ("final_answer", "user", "message"),
    ("final_answer", "assistant", "function_call"), ("final_answer", "assistant", "reasoning")])
async def test_only_explicit_final_assistant_message_can_emit(phase, role, kind):
    texts=[]
    async def sink(t): texts.append(t)
    decoder=ResponseStream(sink)
    e=events(phase)[0];e["item"].update(role=role,type=kind)
    await decoder.feed(e);await decoder.feed(events(phase)[1])
    assert texts == []


async def test_classification_and_terminal_mismatch_fail():
    async def sink(t): pass
    decoder=ResponseStream(sink)
    for e in events("final_answer")[:-1]: await decoder.feed(e)
    end=events("commentary")[-1]
    with pytest.raises(StreamError): await decoder.feed(end)
    decoder=ResponseStream(sink)
    for e in events("final_answer")[:-1]: await decoder.feed(e)
    end=events("final_answer")[-1];end["response"]["output"][0]["content"][0]["text"]="Different"
    with pytest.raises(StreamError): await decoder.feed(end)


async def test_sse_comments_multiline_and_truncation():
    async def lines(values):
        for v in values: yield v
    assert [e async for e in sse_events(lines([": keepalive", "event: ignored", 'data: {"type":',
        'data: "example"}', ""]))] == [{"type":"example"}]
    with pytest.raises(StreamError):
        _ = [e async for e in sse_events(lines(['data: {"type":"x"}']))]


async def test_hermes_truncation_after_acceptance_never_fails_over(monkeypatch):
    monkeypatch.setenv("HERMES_API_KEY","private")
    async def sink(t): pass
    hermes=HermesClient(HermesSettings(base_url="https://example.test/v1"),LunaSettings(),
        transport=httpx.MockTransport(lambda req: httpx.Response(200,headers={"content-type":"text/event-stream"},
            text='data: {"type":"response.created"}\n\n')))
    class Fallback:
        async def answer(self,*args,**kwargs): raise AssertionError("must not replay")
    with pytest.raises(LunaError) as error:
        await HermesWithLuna(hermes,Fallback()).answer("hello",now=datetime.now(),speaker_area=None,
            previous_response_id=None,on_text=sink)
    assert error.value.retry_safe is False


async def test_bridge_delivers_text_before_result_and_disconnect_releases_gate():
    ready=asyncio.Event();release=asyncio.Event();cancelled=asyncio.Event()
    class Core:
        async def handle(self,*args,on_text,**kwargs):
            try:
                await on_text("Hello ");ready.set();await release.wait()
                return SimpleNamespace(request_id="r",outcome="answered",response_mode="speak",reply="Hello world.")
            finally: cancelled.set()
    runtime=UserRuntime(Core());key="k"*32
    async with TestClient(TestServer(create_app({"u":runtime},key))) as client:
        payload={"text":"hello","user_id":"u","conversation_id":"c"}
        response=await client.post('/v1/conversation/stream',json=payload,headers={"Authorization":"Bearer "+key})
        await asyncio.wait_for(ready.wait(),1)
        assert await asyncio.wait_for(response.content.readline(),1)==b'event: text\n'
        assert runtime.gate.locked()
        response.close()
        await asyncio.wait_for(cancelled.wait(),2)
        await asyncio.sleep(.15)
        assert not runtime.gate.locked()
        cancelled.clear();release.set()
        response=await client.post('/v1/conversation/stream',json=payload,headers={"Authorization":"Bearer "+key})
        frames=await response.text()
        assert frames.count('event: text')==2
        assert frames.index('event: result')<frames.index('event: done')
        assert 'Hello world.' in frames


async def test_bounded_events_indexes_and_sequence():
    async def sink(t): pass
    decoder=ResponseStream(sink)
    for bad in (-1, 256, "0", True):
        event=events()[1];event["output_index"]=bad
        with pytest.raises(StreamError): await decoder.feed(event)
    decoder=ResponseStream(sink)
    await decoder.feed({"type":"response.created","sequence_number":4})
    with pytest.raises(StreamError):
        await decoder.feed({"type":"response.created","sequence_number":4})
    decoder=ResponseStream(sink)
    event=events()[1];event["delta"]="x"*65537
    with pytest.raises(StreamError): await decoder.feed(event)


async def test_explicit_terminal_final_excludes_unknown_tool_round_text():
    texts=[]
    async def sink(t):texts.append(t)
    decoder=ResponseStream(sink)
    await decoder.feed({"type":"response.completed","response":{"status":"completed","output":[
        item(text="I will search."), {"type":"function_call","name":"search"},
        item("final_answer",text="Confirmed answer.")]}})
    assert texts==["Confirmed answer."]


async def test_cancelled_hermes_never_fails_over():
    class Cancelled:
        async def answer(self,*a,**kw):raise asyncio.CancelledError()
    class Fallback:
        async def answer(self,*a,**kw):raise AssertionError("must not replay")
    with pytest.raises(asyncio.CancelledError):
        await HermesWithLuna(Cancelled(),Fallback()).answer("hello",previous_response_id=None)


async def test_hermes_stream_preserves_terminal_whitespace(monkeypatch):
    monkeypatch.setenv("HERMES_API_KEY","private")
    text=" Hello world. \n"
    data=events()[-1];data["response"]["output"][0]["content"][0]["text"]=text
    stream="data: "+json.dumps(data)+"\n\n"
    client=HermesClient(HermesSettings(base_url="https://example.test/v1"),LunaSettings(),
        transport=httpx.MockTransport(lambda req:httpx.Response(200,headers={"content-type":"text/event-stream"},text=stream)))
    chunks=[]
    async def sink(t):chunks.append(t)
    reply=await client.answer("hello",now=datetime.now(),speaker_area=None,previous_response_id=None,on_text=sink)
    assert reply.text=="".join(chunks)==text


async def test_orphan_and_missing_terminal_indexes_are_rejected():
    async def sink(t):pass
    decoder=ResponseStream(sink)
    with pytest.raises(StreamError):await decoder.feed(events()[1])
    decoder=ResponseStream(sink)
    await decoder.feed(events()[0]);await decoder.feed(events()[1])
    with pytest.raises(StreamError):
        await decoder.feed({"type":"response.completed","response":{"status":"completed","output":[
            {"type":"message","role":"assistant","content":[]},item(text="Another message")]}})


async def test_bounded_http_decoder_rejects_line_before_unlimited_accumulation():
    from house_intent.streaming import bounded_lines, MAX_EVENT
    async def chunks():
        for _ in range(40):yield b'x'*8192
    with pytest.raises(StreamError):
        _=[line async for line in bounded_lines(chunks())]


async def test_bridge_gate_waits_for_accepted_action_settlement_on_disconnect():
    accepted=asyncio.Event();settle=asyncio.Event();cancelled=asyncio.Event()
    class Core:
        async def handle(self,*args,on_text,**kwargs):
            async def operation():accepted.set();await settle.wait()
            task=asyncio.create_task(operation())
            try:await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled.set();await task;raise
    runtime=UserRuntime(Core());key='k'*32;headers={"Authorization":"Bearer "+key}
    async with TestClient(TestServer(create_app({"u":runtime},key))) as client:
        payload={"text":"action","user_id":"u","conversation_id":"c"}
        response=await client.post('/v1/conversation/stream',json=payload,headers=headers)
        await accepted.wait();response.close();await asyncio.wait_for(cancelled.wait(),2)
        assert runtime.gate.locked()
        busy=await client.post('/v1/conversation',json=payload,headers=headers)
        assert busy.status==429
        settle.set();await asyncio.sleep(.15)
        assert not runtime.gate.locked()


async def test_real_core_waits_for_local_action_before_cancellation_returns():
    from tests.unit.test_core import make_core
    from tests.fakes import FakeJev
    core,ha=await make_core(FakeJev({"intent":"device_control","scope":"one_named","target":"light.alder","light_action":"turn_off"}))
    original=ha.call_service;accepted=asyncio.Event();settle=asyncio.Event()
    async def call_service(*args,**kwargs):
        accepted.set();await settle.wait();return await original(*args,**kwargs)
    ha.call_service=call_service
    task=asyncio.create_task(core.handle("turn off alder",session_id="c"))
    await asyncio.wait_for(accepted.wait(),1);task.cancel();await asyncio.sleep(.02)
    assert not task.done()
    settle.set()
    with pytest.raises(asyncio.CancelledError):await task
    assert len(ha.calls)==1


async def test_luna_sdk_stream_uses_no_retries_and_preserves_text():
    from house_intent.luna import OpenAILuna
    class Event:
        def __init__(self,data):self.data=data
        def model_dump(self):return self.data
    class Stream:
        async def __aenter__(self):return self
        async def __aexit__(self,*a):pass
        def __aiter__(self):return self.events()
        async def events(self):
            for e in events("final_answer"):yield Event(e)
    class SDK:
        def __init__(self):self.responses=self;self.options=[];self.request=None
        def with_options(self,**kw):self.options.append(kw);return self
        async def create(self,**kw):self.request=kw;return Stream()
    sdk=SDK();texts=[]
    async def sink(t):texts.append(t)
    reply=await OpenAILuna(LunaSettings(),client=sdk).answer("hello",now=datetime.now(),speaker_area=None,
        previous_response_id=None,on_text=sink)
    assert sdk.options==[{"max_retries":0}]
    assert sdk.request["stream"] is True
    assert reply.text=="".join(texts)=="Hello world."


async def test_text_done_without_deltas_must_match_terminal():
    async def sink(t):pass
    decoder=ResponseStream(sink)
    await decoder.feed(events()[0])
    await decoder.feed({"type":"response.output_text.done","output_index":0,"content_index":0,"text":"Different"})
    with pytest.raises(StreamError):await decoder.feed(events()[-1])


async def test_repeated_core_cancellation_retains_accepted_action():
    from tests.unit.test_core import make_core
    from tests.fakes import FakeJev
    core,ha=await make_core(FakeJev({"intent":"device_control","scope":"one_named","target":"light.alder","light_action":"turn_off"}))
    original=ha.call_service;accepted=asyncio.Event();settle=asyncio.Event();action_cancelled=asyncio.Event()
    async def call_service(*args,**kwargs):
        accepted.set()
        try:await settle.wait()
        except asyncio.CancelledError:action_cancelled.set();raise
        return await original(*args,**kwargs)
    ha.call_service=call_service
    task=asyncio.create_task(core.handle("turn off alder",session_id="c"))
    await asyncio.wait_for(accepted.wait(),1)
    task.cancel();await asyncio.sleep(.02);task.cancel();await asyncio.sleep(.02)
    assert not task.done() and not action_cancelled.is_set()
    settle.set()
    with pytest.raises(asyncio.CancelledError):await task
    assert len(ha.calls)==1 and not action_cancelled.is_set()
