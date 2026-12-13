"""Conversation adapter using HA users or explicitly authorized satellites."""
import base64
import json
import logging
import random
import uuid
from pathlib import Path
from homeassistant.components import conversation
from homeassistant.helpers import chat_session, intent, device_registry, entity_registry
from homeassistant.exceptions import HomeAssistantError
from homeassistant.components.media_player import MediaPlayerEntityFeature
from .client import ServiceError, Transcript


_LOGGER = logging.getLogger(__name__)
ACKNOWLEDGEMENTS = ("On it.", "Working on it.", "One moment.", "Let me check.")


async def async_setup_entry(hass, entry, async_add_entities):
    satellite_users = await hass.async_add_executor_job(
        _load_satellite_users, hass.config.path("house_intent_satellites.json"))
    async_add_entities([JevConversation(entry, satellite_users)])


def _load_satellite_users(path):
    """Load administrator-approved device-to-user mappings; default to deny."""
    try:
        users = json.loads(Path(path).read_text())
    except FileNotFoundError:
        return {}
    if not isinstance(users, dict) or any(
        not isinstance(key, str) or not key or not isinstance(value, str) or not value
        for key, value in users.items()
    ):
        raise ValueError("Satellite mappings must contain device IDs and HA user IDs")
    return users


class JevConversation(conversation.ConversationEntity):
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(self, entry, satellite_users=None):
        self.entry = entry
        self.satellite_users = satellite_users or {}
        self.client = entry.runtime_data["core"]
        self._attr_name = "Jev"
        self._attr_unique_id = entry.entry_id + "-conversation"
        self._attr_supports_streaming = entry.runtime_data.get("streaming_enabled") is True

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.hass.data["house_intent"]["agents"][self.entity_id] = self.entry

    async def async_will_remove_from_hass(self):
        self.hass.data["house_intent"]["agents"].pop(self.entity_id, None)
        await super().async_will_remove_from_hass()

    @property
    def supported_languages(self):
        return ["en"]

    def _acknowledge(self, user_input):
        """Announce on the input satellite independently of the answer's audio stream."""
        if not user_input.device_id:
            return
        registry = entity_registry.async_get(self.hass)
        tts_entity = registry.async_get_entity_id("tts", "house_intent", self.entry.entry_id + "-tts")
        players = [entity.entity_id for entity in entity_registry.async_entries_for_device(registry, user_input.device_id)
                   if entity.entity_id.startswith("media_player.") and not entity.disabled_by
                   and (state := self.hass.states.get(entity.entity_id)) is not None
                   and state.state not in ("unavailable", "unknown")
                   and state.attributes.get("supported_features", 0) & MediaPlayerEntityFeature.MEDIA_ANNOUNCE]
        if not tts_entity or not players:
            return
        message = random.choice(ACKNOWLEDGEMENTS)

        async def announce():
            try:
                await self.hass.services.async_call("tts", "speak", {
                    "media_player_entity_id": players[0], "message": message, "cache": True,
                }, target={"entity_id": tts_entity}, blocking=True, context=user_input.context)
            except HomeAssistantError:
                _LOGGER.warning("Could not play Hermes acknowledgement on the input satellite")

        self.entry.async_create_background_task(self.hass, announce(), "Hermes acknowledgement")

    async def _async_handle_message(self, user_input, chat_log):
        # The base async_process owns the HA chat/session lifecycle.
        cid = chat_log.conversation_id or user_input.conversation_id or uuid.uuid4().hex
        response = intent.IntentResponse(language=user_input.language)
        partial_text = ""
        try:
            device = None
            if user_input.device_id:
                device = device_registry.async_get(self.hass).async_get(user_input.device_id)
            user_id = user_input.context.user_id or (
                self.satellite_users.get(user_input.device_id) if device else None)
            if not user_id:
                raise ServiceError("This voice request has no authenticated or authorized Home Assistant user")
            area = device.area_id if device else None
            payload = {
                "text": str(user_input.text), "user_id": user_id,
                "conversation_id": cid, "speaker_area": area,
            }
            if isinstance(user_input.text, Transcript):
                payload["speaker_id"] = user_input.text.speaker_id
                pcm, user_input.text.pcm = user_input.text.pcm, None
                if pcm and self.entry.runtime_data.get("astra_audio") is True:
                    payload["pcm16"] = base64.b64encode(pcm).decode("ascii")
            elif not user_input.context.user_id:
                # Satellite authorization selects HA permissions, never a speaker.
                payload["speaker_id"] = None
            if device is not None:
                payload["device_id"] = user_input.device_id
            _LOGGER.debug("Conversation transcript metadata preserved: %s; speaker_id=%r",
                          isinstance(user_input.text, Transcript), payload.get("speaker_id"))
            if self._attr_supports_streaming:
                if self.entry.runtime_data.get("session_supported"):
                    payload["routing_events"] = True
                result = None

                async def deltas():
                    nonlocal result, partial_text
                    started = False
                    acknowledged = False
                    async for event in self.client.converse_stream(payload):
                        if event["type"] == "agent":
                            from .session import notify
                            notify(self.hass, self.entity_id, user_id, cid,
                                   {"agent": event["agent"], "session_mode": event["session_mode"]})
                            if event["agent"] == "hermes" and not acknowledged:
                                acknowledged = True
                                self._acknowledge(user_input)
                        elif event["type"] == "text":
                            partial_text += event["text"]
                            if not started:
                                yield {"role": "assistant"}
                                started = True
                            yield {"content": event["text"]}
                        elif event["type"] == "result":
                            result = event["result"]

                async for _content in chat_log.async_add_delta_content_stream(user_input.agent_id, deltas()):
                    pass
                if result is None:
                    raise ServiceError("Conversation stream ended without a result")
            else:
                result = await self.client.request("/v1/conversation", json=payload)
                chat_log.async_add_assistant_content_without_tools(conversation.AssistantContent(
                    agent_id=user_input.agent_id, content=result["reply"]))
            from .session import notify
            if result.get("agent"):
                notify(self.hass, self.entity_id, user_id, cid,
                       {"agent": result["agent"], "session_mode": result["session_mode"]})
            if result["outcome"] in ("error", "refused", "unsupported"):
                response.async_set_error(intent.IntentResponseErrorCode.FAILED_TO_HANDLE, result["reply"])
            else:
                response.response_type = (intent.IntentResponseType.ACTION_DONE if result["outcome"] == "executed"
                                          else intent.IntentResponseType.QUERY_ANSWER)
            metadata = {
                "version": 1, "outcome": result["outcome"], "response_mode": result["response_mode"],
                "request_id": result["request_id"], "agent": result.get("agent"),
                "session_mode": result.get("session_mode"),
            }
            # "ha_jev" is the pre-rename key; the home dashboard still reads it.
            response.async_set_speech(result["reply"], extra_data={"house_intent": metadata, "ha_jev": metadata})
            more = result["outcome"] == "clarify"
            # Satellites can reach Hermes without a dashboard expert-mode lease.
            # ESPHome starts the next pipeline after playback finishes.
            if (getattr(user_input, "satellite_id", None) and result.get("agent") == "hermes"
                    and result["outcome"] in ("answered", "clarify", "executed")):
                session = chat_session.current_session.get()
                if session and session.conversation_id == cid and self.entry.runtime_data.get("speech"):
                    pending = self.entry.runtime_data.setdefault("hermes_followups", set())
                    if cid not in pending:
                        pending.add(cid)
                        session.async_on_cleanup(lambda: pending.discard(cid))
                    more = True
            return conversation.ConversationResult(response, cid, more)
        except (ServiceError, KeyError, TypeError):
            response.async_set_error(intent.IntentResponseErrorCode.FAILED_TO_HANDLE, "The Jev voice service is unavailable or this user is not configured.")
            if partial_text:
                # Keep safe text visible; native Assist already consumed these
                # deltas if streaming started. Never issue a second core request.
                response.async_set_speech(partial_text, extra_data={"house_intent": {
                    "version": 1, "outcome": "error", "response_mode": "speech", "partial": True}})
            return conversation.ConversationResult(response, cid)
