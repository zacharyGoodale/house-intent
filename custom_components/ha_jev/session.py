"""Voice lifecycle controls over HA's existing authenticated websocket."""
import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import callback
from .client import ServiceError


@callback
def async_register(hass):
    registry = hass.data.setdefault("ha_jev", {})
    registry.setdefault("agents", {})
    registry.setdefault("listeners", {})
    if registry.get("session_registered"):
        return
    websocket_api.async_register_command(hass, async_session)
    websocket_api.async_register_command(hass, async_events)
    registry["session_registered"] = True


@websocket_api.websocket_command({
    vol.Required("type"): "ha_jev/session",
    vol.Required("agent_id"): str,
    vol.Required("action"): vol.In(("capabilities", "start", "touch", "end")),
    vol.Optional("conversation_id"): vol.All(str, vol.Length(min=1, max=128)),
    vol.Optional("mode", default="simple"): vol.In(("simple", "expert")),
})
@websocket_api.async_response
async def async_session(hass, connection, msg):
    entry = hass.data["ha_jev"]["agents"].get(msg["agent_id"])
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
    for listener in tuple(hass.data["ha_jev"].get("listeners", {}).get((agent_id, user_id, conversation_id), ())):
        listener(event)


@websocket_api.websocket_command({
    vol.Required("type"): "ha_jev/session/events",
    vol.Required("agent_id"): str,
    vol.Required("conversation_id"): vol.All(str, vol.Length(min=1, max=128)),
})
@callback
def async_events(hass, connection, msg):
    registry = hass.data["ha_jev"]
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
