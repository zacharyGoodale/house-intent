"""Minimal MCP server (Streamable HTTP, JSON responses) exposing one tool: ask_house.

Each MCP bearer key belongs to exactly one configured Home Assistant user, so the
caller can never pick an identity, person or token. The tool only forwards text to
that user's Core: Jev routing, safety policy and confirmations all still apply.
Serve it on loopback and reach it through `tailscale serve`; never on a LAN port.
"""
from __future__ import annotations

import hmac
import uuid

from aiohttp import web

SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
SERVER_INFO = {"name": "house-intent", "title": "House Intent", "version": "0.1.0"}
INSTRUCTIONS = ("Controls and answers questions about the user's home through House Intent. "
                "Pass the user's request as natural language, as if spoken to a voice assistant. "
                "Call ask_house directly whenever the user names a device, room, scene or command, even "
                "loosely: House Intent resolves names itself, so a lookup first only adds latency. "
                "Use list_devices only for discovery: the user asks what exists, or the request is too "
                "vague to phrase without knowing the home. "
                "If the reply asks a question or asks for confirmation, relay it to the user and send "
                "their answer as the next ask_house call.")
ASK_TOOL = {
    "name": "ask_house",
    "title": "Ask the house",
    "description": ("Send one natural-language home request (e.g. 'turn off all the lights', "
                    "'are any doors open?', 'what's on my calendar today') to House Intent. "
                    "Returns the spoken reply. Follow-ups such as 'yes' or a clarification answer "
                    "continue the same conversation. Call it directly with the user's own words when they "
                    "name a device, room, scene or command; don't call list_devices first. House Intent "
                    "resolves names and says when something doesn't exist."),
    "inputSchema": {
        "type": "object",
        "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 4000,
                                "description": "The request, phrased as the user would say it."}},
        "required": ["text"],
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False,
                    "openWorldHint": True},
}
LIST_TOOL = {
    "name": "list_devices",
    "title": "List the home's devices",
    "description": ("List the rooms, devices, modes/scenes and lists House Intent knows about, by friendly "
                    "name, with each device's kind and whether voice can control it (otherwise it can only "
                    "be asked about). For discovery only: when the user asks what devices, rooms or scenes "
                    "exist, or a request is too vague to send without knowing the home. Not needed before "
                    "ask_house when the user already names what they want."),
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
                    "openWorldHint": False},
}
TOOLS = (ASK_TOOL, LIST_TOOL)
_FALLBACK_REPLY = {"executed": "Done.", "error": "Something went wrong."}


def _result(msg_id, result):
    return web.json_response({"jsonrpc": "2.0", "id": msg_id, "result": result})


def _error(msg_id, code, message, status=200):
    return web.json_response({"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}},
                             status=status)


def _text(text, is_error=False, structured=None):
    out = {"content": [{"type": "text", "text": text}], "isError": is_error}
    if structured is not None:
        out["structuredContent"] = structured
    return out


def _inventory_text(inv) -> str:
    """Compact plain text for the model; structuredContent carries the same data as JSON."""
    lines = []
    for room in inv["rooms"]:
        lines.append(f"{room['name']}:")
        for d in room["devices"]:
            extra = "" if d["controllable"] else ", ask only"
            aka = f" (also: {', '.join(d['aliases'])})" if d.get("aliases") else ""
            lines.append(f"  - {d['name']} [{d['kind']}{extra}]{aka}")
    if inv["modes"]:
        lines.append("Modes and scenes: " + ", ".join(inv["modes"]))
    if inv["lists"]:
        lines.append("Lists: " + ", ".join(inv["lists"]))
    return "\n".join(lines) or "No devices are exposed to House Intent."


def create_mcp_app(users_by_key: dict[str, object]) -> web.Application:
    """users_by_key maps an MCP bearer key to that user's UserRuntime."""
    if not users_by_key:
        raise ValueError("At least one MCP key is required")
    for key in users_by_key:
        if len(key) < 32:
            raise ValueError("MCP keys must contain at least 32 characters")
    keys = [(("Bearer " + k).encode("utf-8"), runtime) for k, runtime in users_by_key.items()]

    def caller(request):
        presented = request.headers.get("Authorization", "").encode("utf-8")
        found = None
        for expected, runtime in keys:  # compare against every key: no early-exit timing signal
            if hmac.compare_digest(presented, expected):
                found = runtime
        return found

    async def handle(request):
        # DNS-rebinding guard: agents don't send Origin; browsers always do.
        if request.headers.get("Origin"):
            raise web.HTTPForbidden(text="Browser origins are not allowed")
        runtime = caller(request)
        if runtime is None:
            raise web.HTTPUnauthorized(headers={"WWW-Authenticate": 'Bearer realm="house-intent"'})
        if request.method != "POST":
            raise web.HTTPMethodNotAllowed(request.method, ["POST"])
        try:
            msg = await request.json()
        except (ValueError, UnicodeError):
            return _error(None, -32700, "Parse error", status=400)
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _error(None, -32600, "Expected one JSON-RPC 2.0 message", status=400)
        method, msg_id = msg.get("method"), msg.get("id")
        if not isinstance(method, str):
            return web.Response(status=202)  # a response or ack from the client; nothing to do
        if "id" not in msg:
            return web.Response(status=202)  # notification (e.g. notifications/initialized)
        params = msg.get("params") or {}
        if not isinstance(params, dict):
            return _error(msg_id, -32602, "Invalid params")

        if method == "initialize":
            asked = params.get("protocolVersion")
            response = _result(msg_id, {
                "protocolVersion": asked if asked in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": INSTRUCTIONS,
            })
            response.headers["Mcp-Session-Id"] = uuid.uuid4().hex
            return response
        if method == "ping":
            return _result(msg_id, {})
        if method == "tools/list":
            return _result(msg_id, {"tools": list(TOOLS)})
        if method != "tools/call":
            return _error(msg_id, -32601, "Method not found")

        args = params.get("arguments") or {}
        if params.get("name") == LIST_TOOL["name"]:
            inventory = runtime.core.catalog.inventory()
            return _result(msg_id, _text(_inventory_text(inventory), structured=inventory))
        if params.get("name") != ASK_TOOL["name"]:
            return _error(msg_id, -32602, "Unknown tool")
        text = args.get("text") if isinstance(args, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            return _result(msg_id, _text("text must contain 1–4000 characters", is_error=True))
        # Session ID keeps clarifications/confirmations together; Core state is per user anyway.
        session = request.headers.get("Mcp-Session-Id", "")
        session = "mcp:" + (session if 0 < len(session) <= 128 else "default")
        if runtime.gate.locked():
            return _result(msg_id, _text("The house is busy with another request; try again in a moment.",
                                         is_error=True))
        async with runtime.gate:
            result = await runtime.core.handle(text, speaker_area=None, session_id=session, person=runtime.person)
        outcome = str(result.outcome)
        reply = result.reply or _FALLBACK_REPLY.get(outcome, "")
        return _result(msg_id, _text(reply, is_error=outcome == "error",
                                     structured={"outcome": outcome, "reply": reply,
                                                 "request_id": result.request_id}))

    app = web.Application(client_max_size=16384)
    app.router.add_route("*", "/mcp", handle)
    return app

