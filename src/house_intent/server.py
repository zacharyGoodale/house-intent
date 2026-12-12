"""Trusted HA-only HTTP bridge. Every user's Core uses that user's HA token."""
from __future__ import annotations

import argparse
import base64
import asyncio
import hmac
import json
import os
import signal
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web

from house_intent.mcp_server import create_mcp_app


@dataclass
class UserRuntime:
    core: object
    person: str | None = None
    gate: asyncio.Lock | None = None

    def __post_init__(self):
        self.gate = asyncio.Lock()


def create_app(users: dict[str, UserRuntime], api_key: str, *, astra_audio: bool = False) -> web.Application:
    """Only the trusted HA custom component may assert user_id; never expose to browsers."""
    if len(api_key) < 32:
        raise ValueError("HOUSE_INTENT_BRIDGE_KEY must contain at least 32 characters")

    max_pcm = 60 * 16000 * 2
    encoded_limit = max_pcm * 4 // 3

    @web.middleware
    async def authenticate(request, handler):
        if not hmac.compare_digest(request.headers.get("Authorization", "").encode("utf-8"), ("Bearer " + api_key).encode("utf-8")):
            raise web.HTTPUnauthorized()
        if astra_audio and request.path in ("/v1/conversation", "/v1/conversation/stream"):
            request = request.clone(client_max_size=encoded_limit + 16384)
        return await handler(request)

    app = web.Application(middlewares=[authenticate], client_max_size=16384)

    async def models(request):
        return web.json_response({"hermes_voice": "astra" if astra_audio else "text", "data": [{"id": "jev", "loaded": bool(users)}], "contract_version": 1, "stream_contract_version": 1, "session_contract_version": 1})

    async def validate(request):
        try:
            data = await request.json()
        except (ValueError, UnicodeError):
            raise web.HTTPBadRequest(text="Invalid JSON") from None
        pcm = data.pop("pcm16", None) if astra_audio and isinstance(data, dict) else None
        if pcm is not None:
            if not isinstance(pcm, str) or not 0 < len(pcm) <= encoded_limit:
                raise web.HTTPBadRequest(text="Invalid PCM length")
            try:
                size = len(base64.b64decode(pcm, validate=True))
            except ValueError:
                raise web.HTTPBadRequest(text="Invalid PCM encoding") from None
            if not size or size % 2:
                raise web.HTTPBadRequest(text="Invalid voice payload")
        if astra_audio and len(json.dumps(data, ensure_ascii=False).encode()) >= 16384:
            raise web.HTTPBadRequest(text="Conversation metadata too large")
        if not isinstance(data, dict) or set(data) - {"text", "user_id", "conversation_id", "speaker_area", "speaker_id", "routing_events", "device_id"}:
            raise web.HTTPBadRequest(text="Invalid conversation fields")
        if type(data.get("routing_events", False)) is not bool:
            raise web.HTTPBadRequest(text="Invalid routing events flag")
        text = data.get("text")
        uid = data.get("user_id")
        cid = data.get("conversation_id")
        area = data.get("speaker_area")
        device_id = data.get("device_id")
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise web.HTTPBadRequest(text="Text must contain 1–4000 characters")
        if not isinstance(uid, str) or uid not in users:
            raise web.HTTPForbidden(text="Home Assistant user is not configured")
        if not isinstance(cid, str) or not cid or len(cid) > 128:
            raise web.HTTPBadRequest(text="Conversation ID required, at most 128 characters")
        if area is not None and (not isinstance(area, str) or len(area) > 128):
            raise web.HTTPBadRequest(text="Invalid speaker area")
        if device_id is not None and (not isinstance(device_id, str) or not device_id or len(device_id) > 128):
            raise web.HTTPBadRequest(text="Invalid device ID")
        speaker_id = data.get("speaker_id")
        if speaker_id is not None and (not isinstance(speaker_id, str)
                or not 0 < len(speaker_id) <= 128 or speaker_id != speaker_id.strip()):
            raise web.HTTPBadRequest(text="Invalid speaker ID")
        runtime = users[uid]
        person = speaker_id if "speaker_id" in data else runtime.person
        return text, cid, area, runtime, person, data.get("routing_events", False), device_id, pcm

    def result_data(result, runtime, cid):
        trace = getattr(getattr(result, "debug", None), "luna", None)
        model = getattr(trace, "model", "")
        agent = "hermes" if model.startswith("hermes/") else "luna" if trace else "jev"
        mode = runtime.core.sessions.voice_mode(cid) if hasattr(runtime.core, "sessions") else "simple"
        return {"agent": agent, "session_mode": mode, "contract_version": 1, "request_id": result.request_id,
                "outcome": str(result.outcome), "response_mode": str(result.response_mode), "reply": result.reply}

    async def converse(request):
        text, cid, area, runtime, person, routing_events, device_id, pcm = await validate(request)
        # Each user's entire core is independent. Same-user sessions serialized to avoid
        # competing pending confirmations; the trusted adapter may assert a speaker but never select a token.
        if runtime.gate.locked():
            raise web.HTTPTooManyRequests(headers={"Retry-After": "1"})
        async with runtime.gate:
            result = await runtime.core.handle(text, speaker_area=area, session_id=cid, person=person,
                                               **({"device_id": device_id} if device_id else {}),
                                               **({"pcm16": pcm} if pcm else {}))
        return web.json_response(result_data(result, runtime, cid))

    async def converse_stream(request):
        text, cid, area, runtime, person, routing_events, device_id, pcm = await validate(request)
        if runtime.gate.locked():
            raise web.HTTPTooManyRequests(headers={"Retry-After": "1"})
        await runtime.gate.acquire()
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream",
            "Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
        queue = asyncio.Queue(maxsize=16)
        emitted = ""
        async def enqueue(event, data):
            await asyncio.wait_for(queue.put((event, data)), timeout=10)
        async def on_text(delta):
            nonlocal emitted
            if not isinstance(delta, str) or len(emitted) + len(delta) > 4000:
                raise ValueError("Invalid streamed text")
            emitted += delta
            await enqueue("text", {"text": delta})
        async def on_agent(agent):
            mode = "expert" if agent in ("hermes", "luna") else runtime.core.sessions.voice_mode(cid)
            await enqueue("agent", {"agent": agent, "session_mode": mode})
        async def produce():
            try:
                async with asyncio.timeout(330):
                    result = await runtime.core.handle(text, speaker_area=area, session_id=cid,
                                                      person=person, on_text=on_text,
                                                      **({"on_agent": on_agent} if routing_events else {}),
                                                      **({"device_id": device_id} if device_id else {}),
                                                      **({"pcm16": pcm} if pcm else {}))
                if not result.reply.startswith(emitted):
                    await enqueue("error", {"message": "Response changed after streaming began"})
                else:
                    suffix = result.reply[len(emitted):]
                    if suffix:
                        await on_text(suffix)
                    await enqueue("result", result_data(result, runtime, cid))
            except Exception:
                await enqueue("error", {"message": "Conversation stream failed"})
            finally:
                # Do not block cancellation while attempting to enqueue terminal state.
                if not asyncio.current_task().cancelling():
                    await enqueue("done", {})
        async def disconnected():
            while request.transport is not None and not request.transport.is_closing():
                await asyncio.sleep(0.1)
        producer = monitor = pending = None
        try:
            await response.prepare(request)
            producer = asyncio.create_task(produce())
            monitor = asyncio.create_task(disconnected())
            seq = 0
            while True:
                pending = asyncio.create_task(queue.get())
                ready, _ = await asyncio.wait({pending, monitor}, return_when=asyncio.FIRST_COMPLETED, timeout=340)
                if not ready or monitor in ready:
                    break
                event, data = pending.result()
                pending = None
                data = {**data, "seq": seq, "stream_contract_version": 1}
                seq += 1
                frame = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                await asyncio.wait_for(response.write(frame.encode()), timeout=10)
                if event == "done":
                    await response.write_eof()
                    break
        except (ConnectionError, RuntimeError, TimeoutError):
            pass
        finally:
            tasks = [t for t in (producer, monitor, pending) if t is not None]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            runtime.gate.release()
        return response

    async def session_control(request):
        try:
            data = await request.json()
        except (ValueError, UnicodeError):
            raise web.HTTPBadRequest(text="Invalid JSON") from None
        if not isinstance(data, dict) or set(data) - {"user_id", "conversation_id", "action", "mode"}:
            raise web.HTTPBadRequest(text="Invalid session fields")
        uid, cid = data.get("user_id"), data.get("conversation_id")
        if not isinstance(uid, str) or uid not in users:
            raise web.HTTPForbidden(text="Home Assistant user is not configured")
        action, mode = data.get("action"), data.get("mode", "simple")
        if action not in ("capabilities", "start", "touch", "end") or mode not in ("simple", "expert"):
            raise web.HTTPBadRequest(text="Invalid session action or mode")
        runtime = users[uid]
        expert = getattr(runtime.core.luna, "sticky_conversation", False)
        result = {"version": 1, "supported": True, "expert_available": expert,
                  "session_mode": "simple", "session_active": False, "lease_seconds": 60}
        if action != "capabilities":
            if not isinstance(cid, str) or not cid or len(cid) > 128:
                raise web.HTTPBadRequest(text="Conversation ID required, at most 128 characters")
            if mode == "expert" and not expert:
                raise web.HTTPForbidden(text="Expert mode unavailable for this user")
            result["conversation_id"] = cid
            result["session_mode"] = runtime.core.sessions.voice_control(cid, action, mode)
            result["session_active"] = runtime.core.sessions.voice_active(cid)
        return web.json_response(result)

    app.router.add_post("/v1/session", session_control)
    app.router.add_get("/v1/models", models)
    app.router.add_post("/v1/conversation", converse)
    app.router.add_post("/v1/conversation/stream", converse_stream)
    return app


async def build_app(args):
    from house_intent.config import load_settings
    from house_intent.core import Core
    from house_intent.ha.real import RealHA
    from house_intent.hermes import make_fallback
    from house_intent.jev import TypeSafeJevClient
    from house_intent.memory import MemoryStore
    from house_intent.obslog import RequestLog

    key = os.environ.get("HOUSE_INTENT_BRIDGE_KEY", "")
    if len(key) < 32:
        raise ValueError("Set HOUSE_INTENT_BRIDGE_KEY to a random secret of at least 32 characters")
    url = os.environ.get("HA_URL", "")
    parsed = urlsplit(url)
    if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1", "localhost"}):
        raise ValueError("HA_URL must use HTTPS (HTTP allowed only on loopback)")
    settings = load_settings(args.config_dir)
    identities = json.loads(Path(args.users_file).read_text())
    if not isinstance(identities, dict) or not identities:
        raise ValueError("Users file must map HA user IDs to token_env and optional person")
    users, resources, mcp_keys = {}, [], {}
    memory = MemoryStore.from_settings(settings.memory)
    log = RequestLog(Path(os.environ.get("HOUSE_INTENT_DATA_DIR") or ".") / settings.log.dir,
                     settings.log.enabled)
    try:
        for uid, config in identities.items():
            if not isinstance(config, dict) or set(config) - {"token_env", "person", "allow_hermes", "mcp_key_env"}:
                raise ValueError("Invalid user configuration")
            token = os.environ.get(config.get("token_env", ""), "")
            if not token:
                raise ValueError("Missing mapped HA user's token environment variable")
            person = config.get("person")
            if person is not None and settings.person(person) is None:
                raise ValueError("Mapped person is absent from people.toml")
            ha = RealHA(url, token, entity_id_map=settings.ha_real.entity_id_map,
                        ca_file=os.environ.get("HA_CA_FILE") or None)
            resources.append(ha)
            await ha.connect()
            current = await ha.current_user()
            if current.get("id") != uid:
                raise ValueError("Mapped HA user ID does not match token owner")
            if args.fallback == "hermes" and (config.get("allow_hermes") is not True or not current.get("is_admin")):
                raise ValueError("Hermes requires explicit allow_hermes and an administrator token; its tools do not inherit caller permissions")
            jev = TypeSafeJevClient(settings.jev)
            resources.append(jev)
            fallback = make_fallback(settings, args.fallback, args.no_llm)
            # Persistent memory shared by configured person policy; no private identity from caller.
            core = await Core.create(settings, ha, jev, fallback,
                                     memory=memory, log=log)
            users[uid] = UserRuntime(core, person)
            if config.get("mcp_key_env"):
                mcp_key = os.environ.get(config["mcp_key_env"], "")
                if len(mcp_key) < 32:
                    raise ValueError("Mapped MCP key environment variable must hold at least 32 characters")
                if mcp_key == key or mcp_key in mcp_keys:
                    raise ValueError("Each MCP key must be unique and differ from HOUSE_INTENT_BRIDGE_KEY")
                mcp_keys[mcp_key] = users[uid]
        app = create_app(users, key, astra_audio=(args.fallback == "hermes" and not args.no_llm
                                                     and settings.hermes.voice_mode == "astra"))
        mcp_app = create_mcp_app(mcp_keys) if mcp_keys else None
    except BaseException:
        for resource in reversed(resources):
            await (resource.aclose() if hasattr(resource, "aclose") else resource.close())
        raise

    async def close(app):
        for resource in reversed(resources):
            await (resource.aclose() if hasattr(resource, "aclose") else resource.close())
    app.on_cleanup.append(close)
    return app, mcp_app


async def serve(args):
    app, mcp_app = await build_app(args)
    runners = []
    try:
        for application, port in ((app, args.port), (mcp_app, args.mcp_port)):
            if application is None:
                continue
            runner = web.AppRunner(application, access_log=None)
            runners.append(runner)
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", port).start()
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):  # systemd stops with SIGTERM; still clean up
            loop.add_signal_handler(sig, stop.set)
        await stop.wait()
    finally:
        for runner in reversed(runners):  # MCP first, bridge (which owns resources) last
            await runner.cleanup()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users-file", required=True, help="JSON HA user ID -> token_env, optional person")
    parser.add_argument("--config-dir", default=None)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--fallback", choices=["luna", "hermes"], default="luna")
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument("--mcp-port", type=int, default=8767,
                        help="loopback port for the MCP endpoint (only when a user sets mcp_key_env)")
    args = parser.parse_args()
    # TLS reverse proxy is the only LAN entry point. Never bind plaintext bearer API to LAN.
    # The MCP app gets its own port so `tailscale serve` can expose it without the bridge.
    try:
        asyncio.run(serve(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
