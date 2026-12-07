"""Private phrase-to-PCM protocol. A bounded session reserves the inference slot."""
import asyncio
from concurrent.futures import TimeoutError as FutureTimeout
import hmac
import json
import threading

from fastapi import WebSocket, WebSocketDisconnect

from .engines import OutputTooLong

MAX_MESSAGE = 8192
MAX_PHRASE = 240
MAX_TEXT = 4000
MAX_SAMPLES = 24000 * 120
CREDIT = 2
INPUT_TIMEOUT = 15
SEND_TIMEOUT = 10
SESSION_TIMEOUT = 120
PCM_QUEUE_SIZE = 20  # at most one second at 50 ms per frame


class ProtocolError(Exception):
    def __init__(self, code):
        self.code = code


def register_streaming(app, settings, engines, executor, acquire, release):
    sessions = set()

    async def shutdown():
        active = list(sessions)
        for task in active:
            task.cancel()
        await asyncio.gather(*active, return_exceptions=True)

    @app.websocket("/v1/audio/speech/stream")
    async def speech_stream(ws: WebSocket):
        authorization = ws.headers.get("authorization", "")
        token = authorization[7:] if authorization.startswith("Bearer ") else ""
        valid = False
        for key in settings.api_keys:
            valid |= hmac.compare_digest(token.encode(), key.encode())
        # Backends only: never accept browser origins or credentials in a URL.
        if not valid or ws.headers.get("origin") is not None or ws.query_params:
            await ws.close(code=1008)
            return
        if not settings.streaming_enabled or settings.tts_backend not in {"kokoro", "elevenlabs"}:
            await ws.close(code=1008)
            return
        if not acquire():
            await ws.accept()
            try:
                await asyncio.wait_for(ws.send_json({"type": "error", "code": "busy"}), SEND_TIMEOUT)
                await asyncio.wait_for(ws.close(code=1013), SEND_TIMEOUT)
            except (WebSocketDisconnect, RuntimeError, OSError, TimeoutError):
                pass
            return
        session_task = asyncio.current_task()
        sessions.add(session_task)
        stopped = threading.Event()
        active_worker = None
        tasks = []
        loop = asyncio.get_running_loop()
        total_samples = 0
        pending = 0
        total_chars = 0
        next_seq = 0
        finished = False
        phrases = asyncio.Queue(maxsize=CREDIT + 1)  # two phrases plus finish marker

        async def send(message):
            await asyncio.wait_for(ws.send_json(message), SEND_TIMEOUT)

        async def receive(timeout=True):
            message = await asyncio.wait_for(ws.receive(), INPUT_TIMEOUT) if timeout else await ws.receive()
            if message["type"] == "websocket.disconnect":
                raise WebSocketDisconnect(message.get("code", 1000))
            raw = message.get("text")
            if raw is None or len(raw.encode("utf-8")) > MAX_MESSAGE:
                raise ProtocolError("invalid_message")
            try:
                value = json.loads(raw)
            except (ValueError, RecursionError):
                raise ProtocolError("invalid_message") from None
            if not isinstance(value, dict):
                raise ProtocolError("invalid_message")
            return value

        async def receiver():
            nonlocal pending, total_chars, next_seq, finished
            while True:
                message = await receive(timeout=not finished)
                kind = message.get("type")
                if kind == "cancel" and set(message) == {"type"}:
                    return "cancelled"
                if kind == "finish" and set(message) == {"type"} and not finished:
                    finished = True
                    phrases.put_nowait(None)
                elif kind == "phrase" and not finished:
                    seq, text = message.get("seq"), message.get("text")
                    if (set(message) != {"type", "seq", "text"} or type(seq) is not int
                            or seq != next_seq or not isinstance(text, str)
                            or not text.strip() or len(text) > MAX_PHRASE):
                        raise ProtocolError("invalid_phrase")
                    if pending >= CREDIT:
                        raise ProtocolError("credit_exceeded")
                    if total_chars + len(text) > MAX_TEXT:
                        raise ProtocolError("text_limit")
                    pending += 1
                    total_chars += len(text)
                    next_seq += 1
                    phrases.put_nowait((seq, text))
                else:
                    raise ProtocolError("invalid_state")

        async def processor():
            nonlocal active_worker, total_samples, pending
            while True:
                phrase = await phrases.get()
                if phrase is None:
                    return "done"
                seq, text = phrase
                await send({"type": "phrase_start", "seq": seq})
                output = asyncio.Queue(maxsize=PCM_QUEUE_SIZE)

                def emit(item):
                    if stopped.is_set():
                        return False
                    delivery = asyncio.run_coroutine_threadsafe(output.put(item), loop)
                    while not stopped.is_set():
                        try:
                            delivery.result(timeout=0.1)
                            return True
                        except FutureTimeout:
                            continue
                    delivery.cancel()
                    return False

                def infer():
                    samples = 0
                    chunks = None
                    try:
                        chunks = engines.synthesize_chunks(text, stopped)
                        for pcm in chunks:
                            if stopped.is_set():
                                break
                            if not isinstance(pcm, bytes) or not pcm or len(pcm) % 2:
                                raise RuntimeError("Invalid PCM")
                            # Defend against alternate engines returning larger segments.
                            samples += len(pcm) // 2
                            if total_samples + samples > MAX_SAMPLES:
                                raise OutputTooLong()
                            for offset in range(0, len(pcm), 2400):
                                if not emit(("pcm", pcm[offset:offset + 2400])):
                                    return
                        if not stopped.is_set() and not samples:
                            raise RuntimeError("Empty PCM")
                        emit(("end", samples))
                    except OutputTooLong:
                        emit(("error", "audio_limit"))
                    except Exception:
                        emit(("error", "engine_unavailable"))
                    finally:
                        if chunks is not None and hasattr(chunks, "close"):
                            chunks.close()  # generator finalization stays on the worker

                active_worker = loop.run_in_executor(executor, infer)
                while True:
                    kind, value = await output.get()
                    if kind == "pcm":
                        await asyncio.wait_for(ws.send_bytes(value), SEND_TIMEOUT)
                    else:
                        await asyncio.shield(active_worker)
                        active_worker = None
                        if kind == "error":
                            raise ProtocolError(value)
                        total_samples += value
                        pending -= 1
                        await send({"type": "phrase_end", "seq": seq, "samples": value})
                        await send({"type": "credit", "available": CREDIT - pending})
                        break

        try:
            await ws.accept()
            async with asyncio.timeout(SESSION_TIMEOUT):
                start = await receive()
                if (set(start) - {"type", "version", "request_id", "model", "voice"}
                        or start.get("type") != "start" or type(start.get("version")) is not int
                        or start["version"] != 1 or not isinstance(start.get("model", "tts"), str)
                        or start.get("model", "tts") not in {"tts", settings.tts_model}
                        or start.get("voice", "default") != "default"
                        or not isinstance(start.get("request_id"), str)
                        or not 1 <= len(start["request_id"]) <= 128):
                    raise ProtocolError("invalid_start")
                await send({"type": "ready", "version": 1, "format": "pcm_s16le", "rate": 24000,
                            "channels": 1, "max_phrase_chars": MAX_PHRASE, "phrase_credit": CREDIT})
                tasks = [asyncio.create_task(receiver()), asyncio.create_task(processor())]
                completed, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                # A simultaneous protocol failure takes precedence over completion.
                for task in completed:
                    if task.exception() is not None:
                        raise task.exception()
                result = "cancelled" if tasks[0] in completed else tasks[1].result()
                stopped.set()
                await send({"type": result, **({"total_samples": total_samples} if result == "done" else {})})
        except ProtocolError as exc:
            stopped.set()
            try:
                await send({"type": "error", "code": exc.code})
            except (WebSocketDisconnect, RuntimeError, OSError, TimeoutError):
                pass
        except TimeoutError:
            stopped.set()
            try:
                await send({"type": "error", "code": "timeout"})
            except (WebSocketDisconnect, RuntimeError, OSError, TimeoutError):
                pass
        except (WebSocketDisconnect, OSError, RuntimeError):
            stopped.set()
        finally:
            stopped.set()
            sessions.discard(session_task)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if active_worker is not None and not active_worker.done():
                # Never free the gate just because the network coroutine finished.
                active_worker.add_done_callback(lambda _: release())
            else:
                release()
            try:
                await asyncio.wait_for(ws.close(), SEND_TIMEOUT)
            except (WebSocketDisconnect, RuntimeError, OSError, TimeoutError):
                pass

    return shutdown
