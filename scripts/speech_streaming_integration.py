"""Local-only TLS/SSE/WSS check of the whole voice streaming path.

Runs the real bridge, the real speech service with fake engines, and the HA
integration's client over verified TLS on loopback. No credentials, services,
playback or model downloads are used. Needs the speech extra and openssl on PATH:

    uv run python scripts/speech_streaming_integration.py [--relaxed-hermes]
"""
import argparse
import asyncio
import socket
import ssl
import sys
import subprocess
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace, ModuleType

import aiohttp
from aiohttp import web
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument('--relaxed-hermes', action='store_true', help='include opt-in Hermes decoder with synthetic legacy SSE and marked think text')
args = parser.parse_args()
sys.path.insert(0, str(ROOT / 'src'))
from house_intent.speech.app import Settings, create_app
from house_intent.server import create_app as create_core_app, UserRuntime

# Load the HA integration's client without Home Assistant installed.
pkg = ModuleType('_ha_integration')
pkg.__path__ = [str(ROOT / 'custom_components/house_intent')]
sys.modules[pkg.__name__] = pkg
from _ha_integration.client import VoiceClient, ServiceError
from _ha_integration.phrases import phrases

TOKEN = 'synthetic-transport-test-key-' * 2
FIRST = 'Rain begins when water vapor cools and condenses into tiny droplets in clouds. '
TAIL = ['When those droplets grow heavy enough, they fall toward the ground as rain.',
        'Water then flows into rivers.', 'The cycle repeats.']
SECOND = ' '.join(TAIL)

async def main(cert, keyfile):
    release = asyncio.Event()
    completed = asyncio.Event()
    accepted = []
    class Core:
        async def handle(self, text, *, on_text=None, **kwargs):
            await on_text(FIRST)
            await release.wait()
            await on_text(SECOND)
            completed.set()
            return SimpleNamespace(request_id='synthetic-request', outcome='answered', response_mode='speech', reply=FIRST+SECOND)
    if args.relaxed_hermes:
        import json
        from datetime import datetime
        import httpx
        from house_intent.config import HermesSettings, LunaSettings
        from house_intent.hermes import HermesClient

        raw = '<think>synthetic hidden text</think>' + FIRST + SECOND
        message = dict(id='synthetic-message', type='message', role='assistant', status='completed',
                       content=[dict(type='output_text', text=raw)])

        class ProviderStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                def frame(event):
                    return ('data: ' + json.dumps(event) + '\n\n').encode()
                yield frame(dict(type='response.output_item.added', output_index=0,
                    item=dict(id=message['id'], type='message', role='assistant', status='in_progress', content=[])))
                yield frame(dict(type='response.output_text.delta', output_index=0, content_index=0,
                                 item_id=message['id'], delta='<thi'))
                yield frame(dict(type='response.output_text.delta', output_index=0, content_index=0,
                                 item_id=message['id'], delta='nk>synthetic hidden text</think>' + FIRST))
                await release.wait()  # first PCM must exist before provider can finish
                yield frame(dict(type='response.output_text.delta', output_index=0, content_index=0,
                                 item_id=message['id'], delta=SECOND))
                yield frame(dict(type='response.output_text.done', output_index=0, content_index=0,
                                 item_id=message['id'], text=raw))
                yield frame(dict(type='response.output_item.done', output_index=0, item=message))
                terminal = {k: v for k, v in message.items() if k not in ('id', 'status')}
                yield frame(dict(type='response.completed', response=dict(id='synthetic-response',
                                 status='completed', output=[terminal])))

        class SyntheticHermes(HermesClient):
            def _key(self):
                return 'synthetic-provider-key'

        provider = SyntheticHermes(HermesSettings(base_url='https://synthetic.invalid/v1', relaxed_streaming=True),
            LunaSettings(), transport=httpx.MockTransport(lambda _: httpx.Response(200,
                headers={'content-type': 'text/event-stream'}, stream=ProviderStream())))

        class Core:
            async def handle(self, text, *, on_text=None, **kwargs):
                reply = await provider.answer(text, now=datetime.now(), speaker_area=None,
                                              previous_response_id=None, on_text=on_text)
                assert reply.response_id == 'synthetic-response'
                assert reply.text == FIRST + SECOND
                completed.set()
                return SimpleNamespace(request_id='synthetic-request', outcome='answered',
                                       response_mode='speech', reply=reply.text)

    class Engines:
        stt = None
        tts = True
        def synthesize_chunks(self, text, cancelled):
            assert threading.current_thread().name.startswith('speech-inference')
            accepted.append(text)
            for _ in range(5):
                if cancelled.is_set():
                    return
                yield b'\x01\x00' * 1200

    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, keyfile)
    runner = web.AppRunner(create_core_app({'test-user': UserRuntime(Core())}, TOKEN), access_log=None)
    await runner.setup()
    core_site = web.TCPSite(runner, '127.0.0.1', 0, ssl_context=tls)
    await core_site.start()
    core_port = core_site._server.sockets[0].getsockname()[1]
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    mini_port = sock.getsockname()[1]
    sock.listen(16)
    config = uvicorn.Config(create_app(Settings((TOKEN,), streaming_enabled=True), Engines()),
        ssl_certfile=cert, ssl_keyfile=keyfile, access_log=False, log_level='error',
        ws='websockets', ws_max_size=8192, ws_max_queue=4, ws_per_message_deflate=False)
    server = uvicorn.Server(config)
    server_task = asyncio.create_task(server.serve(sockets=[sock]))
    producer = None
    try:
        async with asyncio.timeout(5):
            while not server.started:
                if server_task.done():
                    await server_task
                    raise AssertionError('mini failed startup')
                await asyncio.sleep(.01)
        async with aiohttp.ClientSession() as session:
            core = VoiceClient(session, f'https://127.0.0.1:{core_port}', TOKEN, cert, timeout=10)
            mini = VoiceClient(session, f'https://127.0.0.1:{mini_port}', TOKEN, cert, timeout=10)
            core.supports_streaming = mini.supports_streaming = True
            assert (await core.request('/v1/models'))['stream_contract_version'] == 1
            assert (await mini.request('/v1/models'))['capabilities']['speech_stream']['enabled'] is True
            queue = asyncio.Queue(maxsize=2)
            result = None
            async def text_producer():
                nonlocal result
                async for event in core.converse_stream({'text':'Explain rain.', 'user_id':'test-user', 'conversation_id':'test-session'}):
                    if event['type'] == 'text':
                        await queue.put(event['text'])
                    else:
                        result = event['result']
                await queue.put(None)
            async def text_source():
                while (chunk := await queue.get()) is not None:
                    yield chunk
            producer = asyncio.create_task(text_producer())
            pcm = []
            async with asyncio.timeout(10):
                async for chunk in mini.speak_stream(phrases(text_source(), flush_after=.05)):
                    pcm.append(chunk)
                    if not release.is_set():
                        assert not completed.is_set(), 'first PCM waited for core completion'
                        release.set()
            await producer
            assert result['reply'] == FIRST+SECOND
            assert len(pcm) == 20 and len(b''.join(pcm)) == 48000
            assert accepted == [FIRST.strip(), *TAIL]
            await asyncio.sleep(.05)
            assert (await mini.request('/v1/models'))['data'][1]['loaded']
            # A distinct trust store must reject the test certificate.
            untrusted = VoiceClient(session, f'https://127.0.0.1:{mini_port}', TOKEN, timeout=5)
            try:
                await untrusted.request('/v1/models')
            except ServiceError:
                pass
            else:
                raise AssertionError('untrusted TLS accepted')
            if args.relaxed_hermes:
                print('PASS: opt-in Hermes decoder; split think block excluded; ID-less legacy terminal; first PCM precedes provider completion; exact transcript and no replay')
            print('PASS: verified TLS SSE -> phrases -> actual WSS PCM; first PCM precedes core completion; ordered four-phrase reconstruction and two-credit admission; terminal result; wrong CA rejected')
    finally:
        release.set()
        if producer is not None and not producer.done():
            producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)
        server.should_exit = True
        await asyncio.wait_for(server_task, 10)
        await runner.cleanup()

with tempfile.TemporaryDirectory(prefix='voice-streaming-tls-') as directory:
    cert = str(Path(directory) / 'cert.pem')
    keyfile = str(Path(directory) / 'key.pem')
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
        '-keyout', keyfile, '-out', cert, '-days', '1', '-subj', '/CN=localhost',
        '-addext', 'subjectAltName=DNS:localhost,IP:127.0.0.1'], check=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    Path(keyfile).chmod(0o600)
    asyncio.run(main(cert, keyfile))
