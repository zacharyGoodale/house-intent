"""Small TLS-only client; no dependency on the Jev runtime inside HA."""
import asyncio
from contextlib import asynccontextmanager
import io
import logging
import json as json_module
import ssl
import wave
import uuid
from urllib.parse import urlsplit

import aiohttp


_LOGGER = logging.getLogger(__name__)
EOU_PATH = "/v1/audio/eou"
EOU_FRAME = 1024  # 32 ms at 16 kHz, signed PCM16


def eou_supported(models):
    caps = models.get("capabilities") if isinstance(models, dict) else None
    value = caps.get("eou") if isinstance(caps, dict) else None
    return (isinstance(value, dict) and value.get("enabled") is True
            and type(value.get("version")) is int and value["version"] == 1 and value.get("path") == EOU_PATH)


class ServiceError(Exception):
    """A remote voice service failed (never contains credentials)."""


class Transcript(str):
    """Utterance-local metadata preserved by HA's in-process Assist pipeline.

    HA 2026.8 passes SpeechResult.text unchanged to ConversationInput.text.
    JSON/log consumers still see ordinary text; no shared lookup can mix turns.
    """

    def __new__(cls, text, speaker_id=None):
        value = super().__new__(cls, text)
        value.pcm = None
        value.speaker_id = (speaker_id if isinstance(speaker_id, str)
            and 0 < len(speaker_id) <= 128 and speaker_id == speaker_id.strip() else None)
        return value


def streaming_supported(core_models, speech_models, enabled):
    """Negotiate both halves, refusing truthy or malformed capability claims."""
    if enabled is not True or not isinstance(core_models, dict) or not isinstance(speech_models, dict):
        return False
    capabilities = speech_models.get("capabilities")
    capability = capabilities.get("speech_stream") if isinstance(capabilities, dict) else None
    return (type(core_models.get("stream_contract_version")) is int
        and core_models["stream_contract_version"] == 1 and isinstance(capability, dict)
        and capability.get("enabled") is True and type(capability.get("version")) is int
        and capability["version"] == 1 and capability.get("path") == "/v1/audio/speech/stream"
        and capability.get("format") == "pcm_s16le" and type(capability.get("rate")) is int
        and capability["rate"] == 24000 and type(capability.get("channels")) is int
        and capability["channels"] == 1)


def tls_context(url, ca_file=""):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("A credential-free HTTPS base URL is required")
    return ssl.create_default_context(cafile=ca_file or None)


def pcm_wav(pcm):
    if not pcm or len(pcm) % 2 or len(pcm) > 60 * 16000 * 2:
        raise ServiceError("Audio must be PCM16 mono, at most 60 seconds")
    target = io.BytesIO()
    with wave.open(target, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(pcm)
    return target.getvalue()


class VoiceClient:
    def __init__(self, session, url, key, ca_file="", timeout=350):
        if not key or len(key) < 32:
            raise ValueError("Use a random API key with at least 32 characters")
        self.session = session
        self.url = url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {key}"}
        self.ssl = tls_context(url, ca_file)
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self.stream_timeout = timeout
        self.supports_streaming = False

    async def request(self, path, *, json=None, form_factory=None, binary=False):
        # Retry only rejected busy requests. Never retry an accepted command on timeout.
        for attempt in range(4):
            data = form_factory() if form_factory else None
            method = "GET" if json is None and data is None else "POST"
            try:
                async with self.session.request(method, self.url + path, headers=self.headers,
                        ssl=self.ssl, timeout=self.timeout, json=json, data=data,
                        allow_redirects=False) as response:
                    if response.status == 429 and attempt < 3:
                        await response.read()
                        await asyncio.sleep(attempt + 1)
                        continue
                    if response.status != 200:
                        raise ServiceError(f"Voice service returned HTTP {response.status}")
                    if binary:
                        if response.content_type != "audio/wav":
                            raise ServiceError("Expected WAV audio")
                        body = await response.content.read(6 * 1024 * 1024 + 1)
                        # read(n) is not readexactly; continue through the body with a cap.
                        chunks = [body]
                        size = len(body)
                        if size > 6 * 1024 * 1024:
                            raise ServiceError("Speech response too large")
                        async for chunk in response.content.iter_chunked(65536):
                            size += len(chunk)
                            if size > 6 * 1024 * 1024:
                                raise ServiceError("Speech response too large")
                            chunks.append(chunk)
                        audio = b"".join(chunks)
                        with wave.open(io.BytesIO(audio), "rb") as wav:
                            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) != (1, 2, 24000, "NONE"):
                                raise ServiceError("Unexpected speech audio format")
                            frames = wav.getnframes()
                            if not 0 < frames <= 120 * 24000 or len(wav.readframes(frames)) != frames * 2:
                                raise ServiceError("Speech WAV truncated or too long")
                        return audio
                    chunks = []
                    size = 0
                    async for chunk in response.content.iter_chunked(65536):
                        size += len(chunk)
                        if size > 65536:
                            raise ServiceError("JSON response too large")
                        chunks.append(chunk)
                    return json_module.loads(b"".join(chunks))
            except (aiohttp.ClientError, TimeoutError, ValueError, wave.Error, EOFError) as err:
                raise ServiceError("Voice service unavailable or invalid response") from err
        raise ServiceError("Voice service is busy")

    async def detect_end(self, frames, detected):
        """Optional side channel. A failed or slow detector never ends a turn."""
        try:
            async with asyncio.timeout(65), self.open_speech_socket(EOU_PATH) as socket:
                for number in range(1, 1876):
                    frame = await frames.get()
                    async with asyncio.timeout(0.5):
                        await socket.send_bytes(frame)
                        reply = await receive_json(socket)
                    if (type(reply.get("frame")) is not int or reply["frame"] != number
                            or type(reply.get("stop")) is not bool):
                        return "invalid_reply"
                    if reply["stop"]:
                        detected.set_result(number * EOU_FRAME)
                        return
        except asyncio.TimeoutError:
            return "timeout"
        except aiohttp.WSServerHandshakeError as exc:
            return f"http_{exc.status}"
        except (ServiceError, aiohttp.ClientError, OSError, ValueError, RuntimeError):
            return "disconnect"

    async def transcribe(self, pcm):
        audio = pcm_wav(pcm)
        def form():
            data = aiohttp.FormData()
            data.add_field("file", audio, filename="audio.wav", content_type="audio/wav")
            data.add_field("model", "stt")
            return data
        result = await self.request("/v1/audio/transcriptions", form_factory=form)
        if not isinstance(result, dict) or not isinstance(result.get("text"), str):
            raise ServiceError("Invalid transcription")
        text = Transcript(result["text"], result.get("speaker_id"))
        _LOGGER.debug("Transcription speaker_id=%r (field present: %s)", text.speaker_id, "speaker_id" in result)
        return text

    async def speak(self, text):
        if not isinstance(text, str) or not text.strip() or len(text) > 1000:
            raise ServiceError("Speech must contain 1–1000 characters")
        return await self.request("/v1/audio/speech", json={"input": text, "voice": "default", "model": "tts", "response_format": "wav"}, binary=True)

    async def converse_stream(self, payload):
        """Read an accepted conversation once; never reconnect or replay it."""
        if self.supports_streaming is not True:
            raise ServiceError("Conversation streaming is not enabled")
        result = None
        text = ""
        done = False
        last_seq = -1
        try:
            async with asyncio.timeout(self.stream_timeout):
                async with self.session.post(self.url + "/v1/conversation/stream", json=payload,
                        headers=self.headers, ssl=self.ssl, allow_redirects=False,
                        timeout=self.timeout) as response:
                    if response.status != 200 or response.content_type != "text/event-stream":
                        raise ServiceError("Conversation stream was rejected")
                    async for event, data in sse_events(response.content):
                        seq = data.get("seq")
                        if (type(data.get("stream_contract_version")) is not int
                                or data["stream_contract_version"] != 1 or type(seq) is not int
                                or seq <= last_seq):
                            raise ServiceError("Invalid conversation event sequence")
                        last_seq = seq
                        if done:
                            raise ServiceError("Unexpected event after conversation completion")
                        if event == "agent":
                            if data.get("agent") not in ("jev", "hermes", "luna") or data.get("session_mode") not in ("simple", "expert"):
                                raise ServiceError("Invalid routing event")
                            yield {"type": "agent", "agent": data["agent"], "session_mode": data["session_mode"]}
                        elif event == "text":
                            delta = data.get("text")
                            if result is not None or not isinstance(delta, str):
                                raise ServiceError("Invalid conversation text")
                            text += delta
                            if len(text) > 4000:
                                raise ServiceError("Conversation text exceeds 4000 characters")
                            if delta:
                                yield {"type": "text", "text": delta}
                        elif event == "result":
                            if result is not None or data.get("stream_contract_version") != 1:
                                raise ServiceError("Invalid conversation result")
                            if (not isinstance(data.get("reply"), str) or data["reply"] != text
                                    or type(data.get("contract_version")) is not int or data["contract_version"] != 1
                                    or data.get("outcome") not in {"executed", "answered", "clarify", "error", "refused", "unsupported"}
                                    or data.get("response_mode") not in {"chime_success", "chime_error", "speech"}
                                    or not isinstance(data.get("request_id"), str)
                                    or not 0 < len(data["request_id"]) <= 128):
                                raise ServiceError("Invalid conversation result")
                            result = data
                            # Delay exposing a completed result until the terminal marker.
                        elif event == "error":
                            raise ServiceError("Conversation stream failed; the command must not be replayed")
                        elif event == "done":
                            if result is None:
                                raise ServiceError("Conversation ended without a result")
                            done = True
                        else:
                            raise ServiceError("Unknown conversation event")
                    if not done:
                        raise ServiceError("Conversation stream disconnected; the command must not be replayed")
                    yield {"type": "result", "result": result}
        except (aiohttp.ClientError, TimeoutError, ValueError, UnicodeError) as err:
            raise ServiceError("Conversation stream unavailable; the command must not be replayed") from err

    async def speak_stream(self, phrase_source, *, request_id=None):
        """Duplex phrase/PCM transport; bounded credit and no accepted-stream retries."""
        if self.supports_streaming is not True:
            raise ServiceError("Speech streaming is not enabled")
        request_id = request_id or uuid.uuid4().hex
        if not isinstance(request_id, str) or not 0 < len(request_id) <= 128:
            raise ServiceError("Invalid speech request ID")
        sender = None
        terminal = False
        try:
            async with asyncio.timeout(self.stream_timeout):
                async with self.open_speech_socket() as socket:
                    await socket.send_json({"type": "start", "version": 1,
                        "request_id": request_id, "model": "tts", "voice": "default"})
                    ready = await receive_json(socket)
                    if (ready.get("type") != "ready" or type(ready.get("version")) is not int or ready["version"] != 1
                            or ready.get("format") != "pcm_s16le" or type(ready.get("rate")) is not int or ready["rate"] != 24000
                            or type(ready.get("channels")) is not int or ready["channels"] != 1
                            or type(ready.get("max_phrase_chars")) is not int or ready["max_phrase_chars"] != 240
                            or type(ready.get("phrase_credit")) is not int or ready["phrase_credit"] != 2):
                        raise ServiceError("Invalid speech stream format")
                    condition = asyncio.Condition()
                    sent = 0
                    finished = False
                    total_chars = 0

                    async def send_phrases():
                        nonlocal sent, finished, total_chars
                        iterator = phrase_source.__aiter__()
                        try:
                            async for phrase in iterator:
                                if not isinstance(phrase, str) or not phrase.strip() or len(phrase) > 240:
                                    raise ServiceError("Invalid speech phrase")
                                total_chars += len(phrase)
                                if total_chars > 4000:
                                    raise ServiceError("Speech text exceeds 4000 characters")
                                async with condition:
                                    # Absolute server credit snapshots can race our sends.
                                    # Own outstanding seq count is the admission authority.
                                    await condition.wait_for(lambda: sent - ended < 2)
                                    seq = sent
                                    sent += 1
                                    await socket.send_json({"type": "phrase", "seq": seq, "text": phrase})
                            finished = True
                            await socket.send_json({"type": "finish"})
                        finally:
                            close = getattr(iterator, "aclose", None)
                            if close is not None:
                                await close()

                    sender = asyncio.create_task(send_phrases())
                    active = None
                    ended = 0
                    phrase_samples = 0
                    total_samples = 0
                    try:
                        while True:
                            message = await receive_with_sender(socket, sender)
                            if message.type == aiohttp.WSMsgType.BINARY:
                                chunk = message.data
                                if active is None or not chunk or len(chunk) > 2400 or len(chunk) % 2:
                                    raise ServiceError("Invalid speech PCM frame")
                                phrase_samples += len(chunk) // 2
                                total_samples += len(chunk) // 2
                                if total_samples > 120 * 24000:
                                    raise ServiceError("Speech exceeds 120 seconds")
                                yield chunk
                                continue
                            data = json_message(message)
                            kind = data.get("type")
                            if kind == "phrase_start":
                                if active is not None or type(data.get("seq")) is not int or data["seq"] != ended or ended >= sent:
                                    raise ServiceError("Invalid speech phrase order")
                                active = ended
                                phrase_samples = 0
                            elif kind == "phrase_end":
                                if (active is None or type(data.get("seq")) is not int or data["seq"] != active
                                        or type(data.get("samples")) is not int or data["samples"] != phrase_samples or phrase_samples == 0):
                                    raise ServiceError("Invalid speech phrase completion")
                                active = None
                                ended += 1
                                async with condition:
                                    condition.notify_all()
                            elif kind == "credit":
                                available = data.get("available")
                                if type(available) is not int or not 0 <= available <= 2:
                                    raise ServiceError("Invalid speech credit")
                                # Informational snapshot; never reset outstanding count.
                            elif kind == "done":
                                if (not finished or active is not None or ended != sent
                                        or type(data.get("total_samples")) is not int or data["total_samples"] != total_samples):
                                    raise ServiceError("Incomplete speech stream")
                                terminal = True
                                await sender
                                return
                            elif kind in {"error", "cancelled"}:
                                raise ServiceError("Speech stream failed")
                            else:
                                raise ServiceError("Unknown speech event")
                    finally:
                        sender.cancel()
                        await asyncio.gather(sender, return_exceptions=True)
                        if not terminal and not socket.closed:
                            try:
                                async with asyncio.timeout(0.5):
                                    await socket.send_json({"type": "cancel"})
                            except (aiohttp.ClientError, TimeoutError, ConnectionError):
                                pass
        except (aiohttp.ClientError, TimeoutError, ValueError, UnicodeError) as err:
            raise ServiceError("Speech stream unavailable") from err

    @asynccontextmanager
    async def open_speech_socket(self, path="/v1/audio/speech/stream"):
        # ws_connect has no public allow_redirects option. Reject redirects at
        # its trace hook before following; borrow HA's pool without owning it.
        trace = aiohttp.TraceConfig()

        async def reject_redirect(*args):
            raise ServiceError("Speech WebSocket redirects are forbidden")

        trace.on_request_redirect.append(reject_redirect)
        async with aiohttp.ClientSession(connector=self.session.connector,
                connector_owner=False, timeout=self.timeout, trace_configs=[trace]) as session:
            async with session.ws_connect(self.url + path,
                    headers=self.headers, ssl=self.ssl, max_msg_size=16384,
                    heartbeat=10, autoping=True) as socket:
                yield socket


async def sse_events(content):
    """Incremental SSE decoder with bounded lines/events across arbitrary splits."""
    buffer = b""
    event = "message"
    data = []
    size = 0
    async for chunk in content.iter_chunked(4096):
        buffer += chunk
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            line = line.rstrip(b"\r")
            if len(line) > 16384:
                raise ServiceError("Conversation event too large")
            size += len(line)
            if size > 32768:
                raise ServiceError("Conversation event too large")
            if not line:
                if data:
                    payload = json_module.loads(b"\n".join(data))
                    if not isinstance(payload, dict):
                        raise ServiceError("Invalid conversation event")
                    yield event, payload
                event, data, size = "message", [], 0
            elif line.startswith(b"event:"):
                event = line[6:].strip().decode("utf-8")
            elif line.startswith(b"data:"):
                data.append(line[5:].lstrip(b" "))
        if len(buffer) > 16384:
            raise ServiceError("Conversation event too large")
    if buffer or data:
        raise ServiceError("Truncated conversation event")


def json_message(message):
    if message.type != aiohttp.WSMsgType.TEXT:
        raise ServiceError("Speech stream disconnected")
    if len(message.data) > 16384:
        raise ServiceError("Speech event too large")
    data = json_module.loads(message.data)
    if not isinstance(data, dict):
        raise ServiceError("Invalid speech event")
    return data


async def receive_json(socket):
    return json_message(await socket.receive())


async def receive_with_sender(socket, sender):
    """Sender errors must wake the receiver; otherwise failed text input hangs."""
    receive = asyncio.create_task(socket.receive())
    try:
        if sender.done():
            sender.result()
            return await receive
        ready, _ = await asyncio.wait({receive, sender}, return_when=asyncio.FIRST_COMPLETED)
        if sender in ready:
            sender.result()
        return await receive
    finally:
        if not receive.done():
            receive.cancel()
            await asyncio.gather(receive, return_exceptions=True)
