"""HA platform behavior with minimal interfaces matching pinned 2026.8.3 source."""
import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

ROOT = Path(__file__).parents[2] / "custom_components/house_intent"


@pytest.fixture
def modules(monkeypatch):
    def module(name, **values):
        item = ModuleType(name)
        item.__dict__.update(values)
        monkeypatch.setitem(sys.modules, name, item)
        return item
    class Entity:
        pass
    class ConversationEntity(Entity):
        async def async_added_to_hass(self): pass
        async def async_will_remove_from_hass(self): pass
        async def async_process(self, user):
            log = ChatLog(user.conversation_id)
            self.test_log = log
            return await self._async_handle_message(user, log)
    class ChatLog:
        def __init__(self, cid):
            self.conversation_id = cid
            self.contents = []
            self.deltas = []
        def async_add_assistant_content_without_tools(self, content):
            self.contents.append(content.content)
        async def async_add_delta_content_stream(self, agent_id, source):
            text = ""
            async for delta in source:
                self.deltas.append(delta)
                text += delta.get("content", "")
            self.contents.append(text)
            yield SimpleNamespace(content=text)
    class IntentResponse:
        def __init__(self, language): self.language = language
        def async_set_error(self, code, message): self.error = (code, message)
        def async_set_speech(self, speech, extra_data=None): self.speech, self.extra_data = speech, extra_data
    class ConfigFlow:
        def __init_subclass__(cls, **kwargs): pass
    class OptionsFlow:
        def async_create_entry(self, **kwargs): return kwargs
        def async_show_form(self, **kwargs): return kwargs
    class Field(str):
        def __new__(cls, name, default=None, description=None):
            value = str.__new__(cls, name)
            value.default = default
            value.description = description
            return value
    module("voluptuous", Schema=lambda values: values, Required=Field, Optional=Field, In=lambda values: values,
           All=lambda *validators: validators, Length=lambda **kwargs: kwargs, Coerce=lambda kind: kind, Range=lambda **kwargs: kwargs)
    module("homeassistant")
    module("homeassistant.const", Platform=SimpleNamespace(CONVERSATION='conversation', STT='stt', TTS='tts'))
    module("homeassistant.config_entries", ConfigFlow=ConfigFlow, OptionsFlow=OptionsFlow)
    module("homeassistant.components")
    module("homeassistant.helpers")
    module("homeassistant.helpers.chat_session", current_session=SimpleNamespace(get=lambda: None))
    module("pymicro_vad", MicroVad=lambda: SimpleNamespace(Process10ms=lambda frame: float(any(frame))))
    module("homeassistant.components.conversation", ConversationEntity=ConversationEntity,
           AssistantContent=lambda **kwargs: SimpleNamespace(**kwargs),
           ConversationEntityFeature=SimpleNamespace(CONTROL=1),
           ConversationResult=lambda response, cid, more=False: SimpleNamespace(response=response, conversation_id=cid, continue_conversation=more))
    enums = {name: SimpleNamespace(**{value: value for value in values}) for name, values in {
        "AudioFormats": ["WAV"], "AudioCodecs": ["PCM"], "AudioBitRates": ["BITRATE_16"],
        "AudioSampleRates": ["SAMPLERATE_16000"], "AudioChannels": ["CHANNEL_MONO"],
        "SpeechResultState": ["SUCCESS", "ERROR"]}.items()}
    from dataclasses import dataclass

    @dataclass
    class Processing:
        requires_external_vad: bool = True

    class Segmenter:
        before_command_speech_threshold = 0.2
        def __init__(self, timeout_seconds):
            self.frames = round(timeout_seconds * 100)
            self.timed_out = False
        def process(self, seconds, probability):
            assert seconds == 0.01
            self.frames -= 1
            self.timed_out = self.frames == 0
            return not self.timed_out

    module("homeassistant.components.assist_pipeline")
    module("homeassistant.components.assist_pipeline.vad", VoiceCommandSegmenter=Segmenter)
    class SpeechEntity(Entity):
        audio_processing = Processing()
    module("homeassistant.components.stt", SpeechToTextEntity=SpeechEntity,
           SpeechResult=lambda text, state: SimpleNamespace(text=text, state=state), **enums)
    module("homeassistant.components.tts", TextToSpeechEntity=Entity,
           TTSAudioResponse=lambda extension, data_gen: SimpleNamespace(extension=extension, data_gen=data_gen))
    module("homeassistant.exceptions", HomeAssistantError=RuntimeError, ConfigEntryNotReady=RuntimeError)
    module("homeassistant.helpers.aiohttp_client", async_get_clientsession=lambda hass: object())
    module("homeassistant.helpers.selector", TextSelector=lambda config: str,
           TextSelectorConfig=lambda **kwargs: kwargs, TextSelectorType=SimpleNamespace(PASSWORD='password'))
    module("homeassistant.helpers.intent", IntentResponse=IntentResponse,
           IntentResponseType=SimpleNamespace(ACTION_DONE="action_done", QUERY_ANSWER="query_answer"),
           IntentResponseErrorCode=SimpleNamespace(FAILED_TO_HANDLE="failed"))
    module("homeassistant.helpers.device_registry", async_get=lambda hass: SimpleNamespace(async_get=lambda device_id: SimpleNamespace(area_id="kitchen")))
    module("homeassistant.helpers.entity_registry", async_get=lambda hass: SimpleNamespace(),
           async_entries_for_device=lambda registry, device_id: [])
    module("homeassistant.components.media_player", MediaPlayerEntityFeature=SimpleNamespace(MEDIA_ANNOUNCE=1 << 20))
    def websocket_command(schema):
        def mark(f):
            f.ws_type = next(v for k, v in schema.items() if k == "type")
            return f
        return mark
    module("homeassistant.components.websocket_api", async_register_command=lambda hass, handler: hass.data.setdefault(
               "_ws", []).append(handler.ws_type) if isinstance(getattr(hass, "data", None), dict) else None,
           websocket_command=websocket_command, async_response=lambda f: f)
    module("homeassistant.core", callback=lambda f: f, SupportsResponse=SimpleNamespace(OPTIONAL="optional"))
    module("_test_voice_package", __path__=[str(ROOT)], DOMAIN='house_intent')
    loaded = {}
    for name in ("client", "phrases", "session", "conversation", "stt", "tts", "config_flow", "integration"):
        filename = '__init__.py' if name == 'integration' else name + '.py'
        spec = importlib.util.spec_from_file_location("_test_voice_package." + name, ROOT / filename)
        item = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, spec.name, item)
        spec.loader.exec_module(item)
        loaded[name] = item
    return loaded


async def test_conversation_identity_area_and_chime_metadata(modules):
    class Remote:
        def __init__(self): self.calls = []
        async def request(self, path, **kwargs):
            self.calls.append((path, kwargs))
            return {"request_id":"req", "outcome":"clarify", "response_mode":"speech", "reply":"Which room?"}
    remote = Remote()
    entry = SimpleNamespace(entry_id="entry", runtime_data={"core": remote})
    entity = modules["conversation"].JevConversation(entry)
    entity.hass = object()
    user = SimpleNamespace(text="turn it on", context=SimpleNamespace(user_id="user1"),
                           conversation_id="shared", device_id=None, language="en", agent_id="conversation.jev")
    result = await entity.async_process(user)
    assert remote.calls[0][1]["json"] == {"text":"turn it on", "user_id":"user1", "conversation_id":"shared", "speaker_area":None}
    assert result.continue_conversation
    assert result.response.extra_data["house_intent"]["version"] == 1
    user.device_id = "microphone"
    await entity.async_process(user)
    assert remote.calls[-1][1]["json"]["speaker_area"] == "kitchen"
    user.context.user_id = None
    result = await entity.async_process(user)
    assert result.response.error[0] == "failed"
    assert len(remote.calls) == 2


async def test_stt_audio_and_tts_failure_translation(modules):
    class Remote:
        async def transcribe(self, pcm):
            assert pcm == b"\x00\x00" * 2
            return "hello"
        async def speak(self, message):
            raise modules["client"].ServiceError("unavailable")
    entry = SimpleNamespace(entry_id="entry", runtime_data={"speech": Remote()})
    entity = modules["stt"].JevSTT(entry)
    entity.check_metadata = lambda metadata: True
    async def stream():
        yield b"\x00\x00"
        yield b"\x00\x00"
    assert (await entity.async_process_audio_stream(None, stream())).text == "hello"
    async def oversized():
        yield b"x" * (60 * 16000 * 2 + 1)
    assert (await entity.async_process_audio_stream(None, oversized())).state == "ERROR"
    with pytest.raises(RuntimeError, match="unavailable"):
        await modules["tts"].JevTTS(entry).async_get_tts_audio("hello", "en", {})


async def test_native_conversation_streams_before_result_and_adds_final_only_once(modules):
    import asyncio
    barrier = asyncio.Event()
    sent = asyncio.Event()
    class Remote:
        calls = 0
        async def converse_stream(self, payload):
            self.calls += 1
            assert payload['user_id'] == 'trusted-user'
            yield {'type': 'text', 'text': 'First safe sentence. '}
            sent.set()
            await barrier.wait()
            yield {'type': 'text', 'text': 'Last sentence.'}
            yield {'type': 'result', 'result': {'reply': 'First safe sentence. Last sentence.',
                'request_id': 'request', 'outcome': 'answered', 'response_mode': 'speech'}}
    remote = Remote()
    entity = modules['conversation'].JevConversation(SimpleNamespace(entry_id='test',
        runtime_data={'core': remote, 'streaming_enabled': True}))
    user = SimpleNamespace(text='question', context=SimpleNamespace(user_id='trusted-user'),
        device_id=None, conversation_id='conversation', agent_id='conversation.jev', language='en')
    task = asyncio.create_task(entity.async_process(user))
    await sent.wait()
    assert not task.done()
    assert entity.test_log.deltas == [{'role': 'assistant'}, {'content': 'First safe sentence. '}]
    barrier.set()
    result = await task
    assert entity.test_log.contents == ['First safe sentence. Last sentence.']
    assert result.response.speech == 'First safe sentence. Last sentence.'
    assert result.response.extra_data['house_intent']['request_id'] == 'request'
    assert remote.calls == 1


async def test_native_conversation_partial_error_preserves_text_without_retry(modules):
    class Remote:
        calls = 0
        async def converse_stream(self, payload):
            self.calls += 1
            yield {'type': 'text', 'text': 'Safe partial text.'}
            raise modules['client'].ServiceError('failed')
    remote = Remote()
    entity = modules['conversation'].JevConversation(SimpleNamespace(entry_id='test',
        runtime_data={'core': remote, 'streaming_enabled': True}))
    user = SimpleNamespace(text='question', context=SimpleNamespace(user_id='user'),
        device_id=None, conversation_id='conversation', agent_id='conversation.jev', language='en')
    result = await entity.async_process(user)
    assert result.response.speech == 'Safe partial text.'
    assert result.response.extra_data['house_intent']['partial'] is True
    assert result.response.error[0] == 'failed'
    assert remote.calls == 1


async def test_native_tts_yields_one_header_and_pcm_before_final_text(modules):
    import asyncio
    import io
    import wave
    barrier = asyncio.Event()
    closed = asyncio.Event()
    class Remote:
        async def speak_stream(self, source):
            try:
                async for phrase in source:
                    assert len(phrase) <= 240
                    yield b'\x00\x01' * 20
            finally: closed.set()
    async def source():
        yield 'First safe sentence. '
        await barrier.wait()
        yield 'Last safe sentence.'
    entity = modules['tts'].JevTTS(SimpleNamespace(entry_id='test',
        runtime_data={'speech': Remote(), 'streaming_enabled': True}))
    assert entity.async_supports_streaming_input() is True
    response = await entity.async_stream_tts_audio(SimpleNamespace(message_gen=source(),
        language='en', options={'preferred_format': 'mp3'}))
    stream = response.data_gen
    header = await anext(stream)
    with wave.open(io.BytesIO(header)) as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()) == (1, 2, 24000, 0)
    assert await anext(stream) == b'\x00\x01' * 20
    assert not barrier.is_set()
    barrier.set()
    remaining = [chunk async for chunk in stream]
    assert remaining == [b'\x00\x01' * 20]
    assert closed.is_set()


def test_adapter_flags_default_off_and_reject_truthy_values(modules):
    for flag in (None, False, 'true', 1):
        entry = SimpleNamespace(entry_id='test', runtime_data={'core': object(), 'speech': object(), 'streaming_enabled': flag})
        assert modules['conversation'].JevConversation(entry)._attr_supports_streaming is False
        assert modules['tts'].JevTTS(entry).async_supports_streaming_input() is False


async def test_options_flow_preserves_credentials_and_uses_existing_preference(modules):
    flow = modules['config_flow'].JevConfigFlow.async_get_options_flow(None)
    flow.config_entry = SimpleNamespace(data={'streaming_enabled': True, 'speech_key': 'private'},
        options={'streaming_enabled': False})
    form = await flow.async_step_init()
    field = next(iter(form['data_schema']))
    assert field == 'streaming_enabled' and field.default is False
    result = await flow.async_step_init({'streaming_enabled': True})
    assert result['data'] == {'streaming_enabled': True}
    assert flow.config_entry.data['speech_key'] == 'private'


@pytest.mark.parametrize('configured, option, expected', [(None, None, False), (True, False, False), (False, True, True)])
async def test_setup_options_precedence_and_listener_reload(modules, monkeypatch, configured, option, expected):
    integration = modules['integration']
    class Remote:
        supports_streaming = False
        def __init__(self, models): self.models = models
        async def request(self, path): return self.models
    core = Remote({'stream_contract_version': 1})
    speech = Remote({'data': [{'id':'stt'}, {'id':'tts'}], 'capabilities': {'speech_stream': {
        'enabled': True, 'version': 1, 'path': '/v1/audio/speech/stream',
        'format': 'pcm_s16le', 'rate': 24000, 'channels': 1}}})
    remotes = iter([core, speech])
    monkeypatch.setattr(integration, 'VoiceClient', lambda *args: next(remotes))
    called = []
    class Entries:
        async def async_forward_entry_setups(self, entry, platforms): called.append('forward')
        async def async_reload(self, entry_id): called.append(('reload', entry_id))
    async def executor(function, *args): return function(*args)
    hass = SimpleNamespace(async_add_executor_job=executor, config_entries=Entries(), data={})
    def listener(callback):
        called.append(callback)
        return 'unsubscribe'
    entry = SimpleNamespace(entry_id='entry', options={} if option is None else {'streaming_enabled': option},
        data={'core_url':'https://core.example', 'speech_url':'https://speech.example',
            'core_key':'x'*32, 'speech_key':'y'*32, 'streaming_enabled': configured},
        add_update_listener=listener, async_on_unload=lambda callback: called.append(('unload', callback)))
    assert await integration.async_setup_entry(hass, entry) is True
    assert entry.runtime_data['streaming_enabled'] is expected
    assert core.supports_streaming is expected and speech.supports_streaming is expected
    assert ('unload', 'unsubscribe') in called
    await integration.async_update_options(hass, entry)
    assert ('reload', 'entry') in called


def test_session_commands_answer_to_new_and_pre_rename_names(modules):
    hass = SimpleNamespace(data={})
    modules["session"].async_register(hass)
    modules["session"].async_register(hass)  # idempotent
    assert sorted(hass.data["_ws"]) == ["ha_jev/session", "ha_jev/session/events",
                                        "house_intent/session", "house_intent/session/events"]


async def test_setup_without_speech_is_a_conversation_agent_only(modules, monkeypatch):
    integration = modules['integration']
    class Remote:
        supports_streaming = False
        async def request(self, path): return {'stream_contract_version': 1, 'session_contract_version': 1}
    built = []
    def client(*args):
        built.append(args[1])
        return Remote()
    monkeypatch.setattr(integration, 'VoiceClient', client)
    forwarded = []
    class Entries:
        async def async_forward_entry_setups(self, entry, platforms): forwarded.append(platforms)
        async def async_unload_platforms(self, entry, platforms):
            forwarded.append(platforms)
            return True
    async def executor(function, *args): return function(*args)
    hass = SimpleNamespace(async_add_executor_job=executor, config_entries=Entries(), data={})
    entry = SimpleNamespace(entry_id='entry', options={'streaming_enabled': True},
        data={'core_url': 'https://core.example', 'core_key': 'x' * 32, 'speech_url': '', 'speech_key': ''},
        add_update_listener=lambda callback: None, async_on_unload=lambda callback: None)
    assert await integration.async_setup_entry(hass, entry) is True
    assert built == ['https://core.example']
    assert entry.runtime_data['speech'] is None and entry.runtime_data['streaming_enabled'] is False
    assert entry.runtime_data['session_supported'] is True
    assert await integration.async_unload_entry(hass, entry) is True
    assert forwarded == [['conversation'], ['conversation']]


async def test_config_flow_accepts_missing_speech_but_validates_given_speech(modules):
    flow = modules['config_flow'].JevConfigFlow()
    async def executor(function, *args): return function(*args)
    flow.hass = SimpleNamespace(async_add_executor_job=executor)
    flow.async_create_entry = lambda **kwargs: kwargs
    flow.async_show_form = lambda **kwargs: kwargs
    core = {'core_url': 'https://core.example', 'core_key': 'x' * 32, 'core_ca_file': ''}
    result = await flow.async_step_user({**core, 'speech_url': '  ', 'speech_key': '', 'streaming_enabled': True})
    assert result['title'] == 'House Intent'
    assert result['data']['speech_url'] == '' and result['data']['streaming_enabled'] is False
    short = await flow.async_step_user({**core, 'speech_url': 'https://speech.example', 'speech_key': 'short'})
    assert short['errors'] == {'base': 'invalid_config'}
    plain = await flow.async_step_user({**core, 'speech_url': 'http://speech.example', 'speech_key': 'y' * 32})
    assert plain['errors'] == {'base': 'invalid_config'}
    ok = await flow.async_step_user({**core, 'speech_url': 'https://speech.example', 'speech_key': 'y' * 32})
    assert ok['data']['speech_url'] == 'https://speech.example'


@pytest.mark.parametrize("mode", ["stop", "disconnect", "stale", "silent"])
async def test_optional_eou_preserves_original_pcm_and_submits_once(modules, mode, caplog):
    caplog.set_level("INFO", logger="custom_components.house_intent.timing")
    import asyncio
    from contextlib import asynccontextmanager
    import json
    client = modules["client"]
    sent, recordings = [], []
    signal = asyncio.Event()

    class Socket:
        async def send_bytes(self, data):
            sent.append(data)

        async def receive(self):
            if mode == "silent":
                await asyncio.Future()
            if mode == "disconnect":
                raise OSError
            if len(sent) == 3:
                signal.set()
            return SimpleNamespace(type=client.aiohttp.WSMsgType.TEXT, data=json.dumps(
                {"frame": len(sent), "stop": len(sent) == 3}))

    class Remote:
        detect_end = client.VoiceClient.detect_end

        @asynccontextmanager
        async def open_speech_socket(self, path):
            assert path == "/v1/audio/eou"
            yield Socket()

        async def transcribe(self, pcm):
            recordings.append(pcm)
            return client.Transcript("Lights", "riley")

    entry = SimpleNamespace(entry_id="entry", runtime_data={"speech": Remote(), "eou_enabled": True})
    entity = modules["stt"].JevSTT(entry)
    entity.check_metadata = lambda metadata: True
    audio = b"".join(bytes([n]) * 1024 for n in range(12))

    async def stream():
        yield audio[:3072]
        if mode in ("stop", "stale"):
            await asyncio.wait_for(signal.wait(), 1)
        else:
            await asyncio.sleep(.01)
        yield audio[3072:10240 if mode == "stale" else 3392]
        yield audio[10240 if mode == "stale" else 3392:]

    result = await entity.async_process_audio_stream(None, stream())
    assert result.text.speaker_id == "riley"
    assert recordings == [audio[:3392] if mode == "stop" else audio]
    message, = [r.message for r in caplog.records if r.message.startswith("voice_capture ")]
    metrics = json.loads(message.split(" ", 1)[1])
    assert metrics["endpoint"] == {"stop": "eou", "silent": "assist"}.get(mode, mode)
    assert metrics["audio_ms"] == len(recordings[0]) / 32
    assert metrics["capture_ms"] >= 0 and metrics["stt_ms"] >= 0
    assert metrics["status"] == "ok" and metrics["words"] == 1
    assert "Lights" not in message and "riley" not in message
    if mode == "stop":
        assert metrics["signal_ms"] == 96 and metrics["lag_ms"] == 10


@pytest.mark.parametrize("enabled", [True, False])
async def test_astra_audio_only_on_negotiated_voice_turn(modules, enabled):
    import base64
    sent = []

    class Remote:
        async def transcribe(self, pcm):
            return modules["client"].Transcript("Hello", "riley")

        async def request(self, path, **kwargs):
            sent.append(kwargs["json"])
            return {"request_id": "req", "outcome": "answered", "response_mode": "speech", "reply": "Hi"}

    async def stream():
        yield bytes(32000)

    entry = SimpleNamespace(entry_id="entry", runtime_data={
        "speech": Remote(), "core": Remote(), "astra_audio": enabled})
    stt = modules["stt"].JevSTT(entry)
    stt.check_metadata = lambda metadata: True
    text = (await stt.async_process_audio_stream(None, stream())).text
    entity = modules["conversation"].JevConversation(entry)
    user = SimpleNamespace(text=text, context=SimpleNamespace(user_id="user1"),
                           conversation_id="shared", device_id=None, language="en", agent_id="conversation.jev")
    await entity.async_process(user)
    assert sent[0].get("pcm16") == (base64.b64encode(bytes(32000)).decode() if enabled else None)
    assert text.pcm is None
    assert sent[0]["speaker_id"] == "riley"
    await entity.async_process(user)
    assert "pcm16" not in sent[1]


@pytest.mark.parametrize("satellite,agent,outcome,expected", [
    ("assist_satellite.kitchen", "hermes", "answered", True),
    ("assist_satellite.kitchen", "hermes", "error", False),
    ("assist_satellite.kitchen", "jev", "executed", False),
    (None, "hermes", "answered", False),
])
async def test_hermes_followup(modules, satellite, agent, outcome, expected):
    class Remote:
        async def request(self, path, **kwargs):
            return dict(agent=agent, session_mode="simple", request_id="req", outcome=outcome,
                        response_mode="speech", reply="Done.")
        async def transcribe(self, audio):
            assert len(audio) == 9 * 32000
            return "hello"

    entry = SimpleNamespace(entry_id="entry", runtime_data={"core": Remote(), "speech": Remote()})
    entity = modules["conversation"].JevConversation(entry)
    entity.hass = SimpleNamespace(data={"house_intent": {}})
    entity.entity_id = "conversation.jev"
    stt = modules["stt"].JevSTT(entry)
    cleanup = []
    session = SimpleNamespace(conversation_id="abc", async_on_cleanup=cleanup.append)
    modules["stt"].chat_session.current_session.get = lambda: session
    user = SimpleNamespace(text="Hermes hello", context=SimpleNamespace(user_id="user1"),
                           conversation_id="abc", device_id=None, language="en",
                           satellite_id=satellite, agent_id=entity.entity_id)
    assert (await entity.async_process(user)).continue_conversation is expected
    assert bool(stt.followups) is expected
    if not expected:
        return

    async def audio(speak=False):
        for i in range(900):
            yield bytes([int(speak and i == 795)]) * 320

    stt.check_metadata = lambda _: True
    session.conversation_id = "other"
    assert (await stt.async_process_audio_stream(None, audio())).text == "hello"
    session.conversation_id = "abc"
    silent = audio()
    assert (await stt.async_process_audio_stream(None, silent)).text == ""
    assert await anext(silent) == bytes(320)
    assert not stt.followups
    await entity.async_process(user)
    assert (await stt.async_process_audio_stream(None, audio(True))).text == "hello"
    await entity.async_process(user)
    for callback in cleanup:
        callback()
    assert not stt.followups


async def test_stt_limits_long_commands_without_truncating_at_15s(modules):
    entity = modules["stt"].JevSTT(SimpleNamespace(entry_id="test", runtime_data={"speech": object()}))
    assert not entity.audio_processing.requires_external_vad

    async def stream():
        for _ in range(31):
            yield bytes([1]) * 32000

    metrics = {}
    assert len(await entity._capture(stream(), metrics)) == 30 * 32000
    assert metrics["stop_reason"] == "limit"
    assert metrics["audio_ms"] == 30000
