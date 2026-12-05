"""Voice lifecycle controls over HA's existing authenticated websocket."""
import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import callback
from .client import ServiceError


@callback
def async_register(hass):
    registry = hass.data.setdefault("house_intent", {})
    registry.setdefault("agents", {})
    registry.setdefault("listeners", {})
    if registry.get("session_registered"):
        return
    for handler in (async_session, async_events, async_legacy_session, async_legacy_events):
        websocket_api.async_register_command(hass, handler)
    registry["session_registered"] = True


# Clients written before the rename (the home dashboard) still send "ha_jev/..."; both names share one handler.
LEGACY_PREFIX = "ha_jev"
SESSION_FIELDS = {
    vol.Required("agent_id"): str,
    vol.Required("action"): vol.In(("capabilities", "start", "touch", "end")),
    vol.Optional("conversation_id"): vol.All(str, vol.Length(min=1, max=128)),
    vol.Optional("mode", default="simple"): vol.In(("simple", "expert")),
}
EVENTS_FIELDS = {
    vol.Required("agent_id"): str,
    vol.Required("conversation_id"): vol.All(str, vol.Length(min=1, max=128)),
}


@websocket_api.websocket_command({vol.Required("type"): "house_intent/session", **SESSION_FIELDS})
@websocket_api.async_response
async def async_session(hass, connection, msg):
    await _session(hass, connection, msg)


@websocket_api.websocket_command({vol.Required("type"): LEGACY_PREFIX + "/session", **SESSION_FIELDS})
@websocket_api.async_response
async def async_legacy_session(hass, connection, msg):
    await _session(hass, connection, msg)


async def _session(hass, connection, msg):
    entry = hass.data["house_intent"]["agents"].get(msg["agent_id"])
    if entry is None:
        connection.send_error(msg["id"], "not_found", "Jev agent unavailable")
        return
    if not entry.runtime_data.get("session_supported"):
        connection.send_result(msg["id"], {"version": 1, "supported": False, "expert_available": False})
        return
    if msg["action"] != "capabilities" and "conversation_id" not in msg:
        connection.send_error(msg["id"], "invalid_format", "Conversation ID required")
        return
    try:
        result = await entry.runtime_data["core"].request("/v1/session", json={
            "user_id": connection.user.id, "action": msg["action"], "mode": msg["mode"],
            **({"conversation_id": msg["conversation_id"]} if "conversation_id" in msg else {}),
        })
        connection.send_result(msg["id"], result)
    except ServiceError:
        connection.send_error(msg["id"], "session_failed", "Voice session control unavailable")


@callback
def notify(hass, agent_id, user_id, conversation_id, event):
    for listener in tuple(hass.data["house_intent"].get("listeners", {}).get((agent_id, user_id, conversation_id), ())):
        listener(event)


@websocket_api.websocket_command({vol.Required("type"): "house_intent/session/events", **EVENTS_FIELDS})
@callback
def async_events(hass, connection, msg):
    _events(hass, connection, msg)


@websocket_api.websocket_command({vol.Required("type"): LEGACY_PREFIX + "/session/events", **EVENTS_FIELDS})
@callback
def async_legacy_events(hass, connection, msg):
    _events(hass, connection, msg)


def _events(hass, connection, msg):
    registry = hass.data["house_intent"]
    entry = registry["agents"].get(msg["agent_id"])
    if entry is None or not entry.runtime_data.get("session_supported"):
        connection.send_error(msg["id"], "not_supported", "Voice routing events unavailable")
        return
    key = (msg["agent_id"], connection.user.id, msg["conversation_id"])
    listeners = registry["listeners"].setdefault(key, set())
    def listener(event):
        connection.send_message(websocket_api.event_message(msg["id"], event))
    def unsubscribe():
        listeners.discard(listener)
        if not listeners:
            registry["listeners"].pop(key, None)
    listeners.add(listener)
    connection.subscriptions[msg["id"]] = unsubscribe
    connection.send_result(msg["id"], {"version": 1})
