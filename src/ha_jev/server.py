"""Trusted HA-only HTTP bridge. Every user's Core uses that user's HA token."""
from __future__ import annotations

import argparse
import asyncio
import hmac
import json
import os
import signal
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web

from ha_jev.mcp_server import create_mcp_app


@dataclass
class UserRuntime:
    core: object
    person: str | None = None
    gate: asyncio.Lock | None = None

    def __post_init__(self):
        self.gate = asyncio.Lock()


def create_app(users: dict[str, UserRuntime], api_key: str) -> web.Application:
    """Only the trusted HA custom component may assert user_id; never expose to browsers."""
    if len(api_key) < 32:
        raise ValueError("HA_JEV_BRIDGE_KEY must contain at least 32 characters")

    @web.middleware
    async def authenticate(request, handler):
        if not hmac.compare_digest(request.headers.get("Authorization", "").encode("utf-8"), ("Bearer " + api_key).encode("utf-8")):
            raise web.HTTPUnauthorized()
        return await handler(request)

    app = web.Application(middlewares=[authenticate], client_max_size=16384)

    async def models(request):
        return web.json_response({"data": [{"id": "jev", "loaded": bool(users)}], "contract_version": 1})

    async def converse(request):
        try:
            data = await request.json()
        except (ValueError, UnicodeError):
            raise web.HTTPBadRequest(text="Invalid JSON") from None
        if not isinstance(data, dict) or set(data) - {"text", "user_id", "conversation_id", "speaker_area", "device_id"}:
            raise web.HTTPBadRequest(text="Invalid conversation fields")
        text = data.get("text")
        uid = data.get("user_id")
        cid = data.get("conversation_id")
        area = data.get("speaker_area")
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise web.HTTPBadRequest(text="Text must contain 1–4000 characters")
        if not isinstance(uid, str) or uid not in users:
            raise web.HTTPForbidden(text="Home Assistant user is not configured")
        if not isinstance(cid, str) or not cid or len(cid) > 128:
            raise web.HTTPBadRequest(text="Conversation ID required, at most 128 characters")
        if area is not None and (not isinstance(area, str) or len(area) > 128):
            raise web.HTTPBadRequest(text="Invalid speaker area")
        device = data.get("device_id")
        if device is not None and (not isinstance(device, str) or not device or len(device) > 128):
            raise web.HTTPBadRequest(text="Invalid device ID")
        runtime = users[uid]
        # Each user's entire core is independent. Same-user sessions serialized to avoid
        # competing pending confirmations; browser cannot select person or token.
        if runtime.gate.locked():
            raise web.HTTPTooManyRequests(headers={"Retry-After": "1"})
        async with runtime.gate:
            result = await runtime.core.handle(text, speaker_area=area, session_id=cid, person=runtime.person, **({"device_id": device} if device else {}))
        return web.json_response({"contract_version": 1, "request_id": result.request_id,
            "outcome": str(result.outcome), "response_mode": str(result.response_mode), "reply": result.reply})

    app.router.add_get("/v1/models", models)
    app.router.add_post("/v1/conversation", converse)
    return app


async def build_app(args):
    from ha_jev.config import load_settings
    from ha_jev.core import Core
    from ha_jev.ha.real import RealHA
    from ha_jev.hermes import make_fallback
    from ha_jev.jev import TypeSafeJevClient
    from ha_jev.memory import MemoryStore

    key = os.environ.get("HA_JEV_BRIDGE_KEY", "")
    if len(key) < 32:
        raise ValueError("Set HA_JEV_BRIDGE_KEY to a random secret of at least 32 characters")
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
                                     memory=memory)
            users[uid] = UserRuntime(core, person)
            if config.get("mcp_key_env"):
                mcp_key = os.environ.get(config["mcp_key_env"], "")
                if len(mcp_key) < 32:
                    raise ValueError("Mapped MCP key environment variable must hold at least 32 characters")
                if mcp_key == key or mcp_key in mcp_keys:
                    raise ValueError("Each MCP key must be unique and differ from HA_JEV_BRIDGE_KEY")
                mcp_keys[mcp_key] = users[uid]
        app = create_app(users, key)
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
