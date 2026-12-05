"""Incremental HA transport/phrase tests, including real redirect refusal."""
import asyncio
from contextlib import asynccontextmanager
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

ROOT = Path(__file__).parents[2] / 'custom_components/house_intent'


def load(name):
    spec = importlib.util.spec_from_file_location('stream_test_' + name, ROOT / (name + '.py'))
    item = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(item)
    return item


client = load('client')
phrase_module = load('phrases')


class Content:
    def __init__(self, chunks): self.chunks = chunks
    async def iter_chunked(self, size):
        for chunk in self.chunks:
            if isinstance(chunk, asyncio.Event):
                await chunk.wait()
            else:
                yield chunk


class Response:
    status = 200
    content_type = 'text/event-stream'
    def __init__(self, chunks): self.content = Content(chunks)
    async def __aenter__(self): return self
    async def __aexit__(self, *args): pass


class Session:
    def __init__(self, chunks): self.chunks, self.calls = chunks, 0
    def post(self, *args, **kwargs):
        self.calls += 1
        assert kwargs['allow_redirects'] is False
        return Response(self.chunks)


def event(kind, seq, **data):
    return ('event: ' + kind + '\ndata: ' + json.dumps(dict(seq=seq, stream_contract_version=1, **data)) + '\n\n').encode()


def result(reply='Hello there.'):
    return dict(contract_version=1, request_id='request', outcome='answered', response_mode='speech', reply=reply)


def remote(session):
    value = client.VoiceClient(session, 'https://speech.example', 'x' * 32)
    value.supports_streaming = True
    return value


async def test_conversation_delivers_delta_before_completion_and_does_not_replay():
    barrier = asyncio.Event()
    session = Session([event('text', 0, text='Hello there.'), barrier,
        event('result', 1, **result()), event('done', 2)])
    stream = remote(session).converse_stream({})
    assert await anext(stream) == dict(type='text', text='Hello there.')
    completion = asyncio.create_task(anext(stream))
    await asyncio.sleep(0)
    assert not completion.done()
    barrier.set()
    assert (await completion)['result']['reply'] == 'Hello there.'
    with pytest.raises(StopAsyncIteration): await anext(stream)
    assert session.calls == 1


@pytest.mark.parametrize('chunks', [
    [event('text', 0, text='partial')],
    [event('text', 0, text='text'), event('result', 1, **result('different')), event('done', 2)],
    [event('text', 0, text='text'), event('error', 1, message='failed')],
    [event('text', 0, text='text'), event('text', 0, text='duplicate')],
    [b'event: text\ndata: {"text":"no metadata"}\n\n'],
    [event('done', 0)],
])
async def test_conversation_failure_is_terminal_and_never_retried(chunks):
    session = Session(chunks)
    with pytest.raises(client.ServiceError):
        _ = [value async for value in remote(session).converse_stream({})]
    assert session.calls == 1


async def test_sse_arbitrary_splits_keepalives_and_caps():
    body = b': keepalive\r\n\r\n' + event('text', 0, text='Unicode \u2603')
    for split in range(len(body) + 1):
        values = [value async for value in client.sse_events(Content([body[:split], body[split:]]))]
        assert values[0][1]['text'] == 'Unicode \u2603'
    with pytest.raises(client.ServiceError, match='large'):
        _ = [value async for value in client.sse_events(Content([b'x' * 17000]))]


async def test_phrase_timer_flushes_without_cancelling_next_input():
    barrier = asyncio.Event()
    closed = asyncio.Event()
    async def source():
        try:
            yield 'This is the first sentence.'
            await barrier.wait()
            yield ' This is the second sentence.'
        finally:
            closed.set()
    stream = phrase_module.phrases(source(), flush_after=0.01)
    assert await asyncio.wait_for(anext(stream), 1) == 'This is the first sentence.'
    assert not barrier.is_set() and not closed.is_set()
    barrier.set()
    assert [text async for text in stream] == ['This is the second sentence.']
    assert closed.is_set()


async def test_phrase_boundaries_limits_and_cancellation_tail():
    async def source():
        yield 'Dr. Smith measured 3.14 liters. Then he left! '
        yield 'word ' * 100
    values = [text async for text in phrase_module.phrases(source())]
    assert values[0] == 'Dr. Smith measured 3.14 liters.'
    assert values[1] == 'Then he left!'
    assert all(0 < len(text) <= 240 for text in values)
    assert ' '.join(values).split() == ('Dr. Smith measured 3.14 liters. Then he left! ' + 'word ' * 100).split()
    async def too_long(): yield 'x' * 4001
    with pytest.raises(ValueError, match='4000'):
        _ = [text async for text in phrase_module.phrases(too_long())]
    closed = asyncio.Event()
    async def interrupted():
        try:
            yield 'A finished phrase. tail not spoken'
            await asyncio.Event().wait()
        finally: closed.set()
    stream = phrase_module.phrases(interrupted())
    assert await anext(stream) == 'A finished phrase.'
    await stream.aclose()
    assert closed.is_set()


class Socket:
    def __init__(self):
        self.incoming = asyncio.Queue()
        self.outgoing = asyncio.Queue()
        self.sent = []
        self.closed = False
    async def send_json(self, data):
        self.sent.append(data)
        await self.outgoing.put(data)
    async def receive(self): return await self.incoming.get()
    def json(self, **data): self.incoming.put_nowait(SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps(data)))
    def pcm(self, data): self.incoming.put_nowait(SimpleNamespace(type=aiohttp.WSMsgType.BINARY, data=data))


def socket_remote(socket):
    value = remote(None)
    @asynccontextmanager
    async def connection():
        try: yield socket
        finally: socket.closed = True
    value.open_speech_socket = connection
    return value


def ready(socket, **overrides):
    socket.json(**dict(dict(type='ready', version=1, format='pcm_s16le', rate=24000,
        channels=1, max_phrase_chars=240, phrase_credit=2), **overrides))


async def test_duplex_credit_does_not_exceed_two_outstanding_on_stale_snapshot():
    socket = Socket()
    async def source():
        for i in range(4): yield f'Phrase {i}.'
    stream = socket_remote(socket).speak_stream(source())
    first = asyncio.create_task(anext(stream))
    assert (await socket.outgoing.get())['type'] == 'start'
    ready(socket)
    assert (await socket.outgoing.get())['seq'] == 0
    assert (await socket.outgoing.get())['seq'] == 1
    socket.json(type='credit', available=2)  # Snapshot predates our two sends.
    for _ in range(10): await asyncio.sleep(0)
    assert socket.outgoing.empty()
    socket.json(type='phrase_start', seq=0)
    socket.pcm(b'\x00\x01' * 10)
    assert await first == b'\x00\x01' * 10
    async def collect(): return [chunk async for chunk in stream]
    rest = asyncio.create_task(collect())
    for seq in range(4):
        if seq:
            socket.json(type='phrase_start', seq=seq)
            socket.pcm(b'\x00\x01' * 10)
        socket.json(type='phrase_end', seq=seq, samples=10)
        socket.json(type='credit', available=2)
        if seq < 2:
            assert (await socket.outgoing.get())['seq'] == seq + 2
        elif seq == 2:
            assert (await socket.outgoing.get())['type'] == 'finish'
    socket.json(type='done', total_samples=40)
    assert len(await rest) == 3
    assert socket.closed
    assert not any(item['type'] == 'cancel' for item in socket.sent)


async def test_pcm_format_validation_and_cancel_closes_source():
    socket = Socket()
    closed = asyncio.Event()
    async def source():
        try:
            yield 'Hello there.'
            await asyncio.Event().wait()
        finally: closed.set()
    stream = socket_remote(socket).speak_stream(source())
    first = asyncio.create_task(anext(stream))
    await socket.outgoing.get()
    ready(socket)
    await socket.outgoing.get()
    socket.json(type='phrase_start', seq=0)
    socket.pcm(b'\x00\x00')
    assert await first == b'\x00\x00'
    await stream.aclose()
    assert closed.is_set() and socket.closed
    assert socket.sent[-1]['type'] == 'cancel'
    socket = Socket()
    async def one(): yield 'Hello.'
    stream = socket_remote(socket).speak_stream(one())
    task = asyncio.create_task(anext(stream))
    await socket.outgoing.get()
    ready(socket, rate=16000)
    with pytest.raises(client.ServiceError, match='format'): await task


async def test_sender_failure_wakes_receiver_and_cancels():
    socket = Socket()
    async def source():
        raise ValueError('bad text')
        yield ''
    task = asyncio.create_task(anext(socket_remote(socket).speak_stream(source())))
    await socket.outgoing.get()
    ready(socket)
    with pytest.raises(client.ServiceError): await asyncio.wait_for(task, 1)
    assert socket.sent[-1]['type'] == 'cancel'


async def test_websocket_redirect_guard_never_follows_to_second_handler():
    received = []
    async def destination(request):
        received.append(dict(request.headers))
        return web.Response(text='must not be reached')
    async def redirect(request): raise web.HTTPFound('/destination')
    app = web.Application()
    app.router.add_get('/v1/audio/speech/stream', redirect)
    app.router.add_get('/destination', destination)
    async with TestServer(app) as server:
        async with aiohttp.ClientSession() as session:
            value = remote(session)
            value.url = str(server.make_url('')).rstrip('/')  # Controlled loopback fixture only.
            with pytest.raises(client.ServiceError, match='redirects'):
                async with value.open_speech_socket(): pass
    assert received == []


def test_capability_negotiation_is_explicit_and_both_halves_required():
    core = {'stream_contract_version': 1}
    speech = {'capabilities': {'speech_stream': {'enabled': True, 'version': 1,
        'path': '/v1/audio/speech/stream', 'format': 'pcm_s16le', 'rate': 24000, 'channels': 1}}}
    assert client.streaming_supported(core, speech, True) is True
    for flag in (None, False, 1, 'true'):
        assert client.streaming_supported(core, speech, flag) is False
    for broken in ({}, {'capabilities': None}, {'capabilities': {'speech_stream': 'bad'}}):
        assert client.streaming_supported(core, broken, True) is False
    assert client.streaming_supported({'stream_contract_version': True}, speech, True) is False
    for field, invalid in [('enabled', 1), ('version', True), ('channels', True), ('rate', 16000)]:
        changed = json.loads(json.dumps(speech))
        changed['capabilities']['speech_stream'][field] = invalid
        assert client.streaming_supported(core, changed, True) is False
