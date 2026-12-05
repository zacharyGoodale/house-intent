"""Bounded Responses SSE decoding and conservative speech classification."""
from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

TextSink = Callable[[str], Awaitable[None]]
MAX_EVENT = 262144
MAX_TEXT = 4000


class StreamError(ValueError):
    pass


async def sse_events(lines: AsyncIterator[str], *, include_event_name: bool = False) -> AsyncIterator[dict[str, Any]]:
    data: list[str] = []
    size = 0
    event_name = "message"
    async for line in lines:
        if len(line) > MAX_EVENT:
            raise StreamError("Oversized SSE line")
        if not line:
            if data:
                payload = "\n".join(data)
                if payload == "[DONE]":
                    return
                event = json.loads(payload)
                if not isinstance(event, dict):
                    raise StreamError("Invalid SSE object")
                if include_event_name:
                    # Transport metadata wins over payload fields; strict callers keep
                    # their existing object shape unless they explicitly request it.
                    event["_sse_event"] = event_name
                yield event
            data, size = [], 0
            event_name = "message"
        elif line.startswith("event:"):
            event_name = line[6:].removeprefix(" ")
        elif line.startswith("data:"):
            value = line[5:].removeprefix(" ")
            size += len(value)
            if size > MAX_EVENT:
                raise StreamError("Oversized SSE event")
            data.append(value)
    if data:
        raise StreamError("Truncated SSE frame")


async def bounded_lines(chunks: AsyncIterator[bytes]) -> AsyncIterator[str]:
    import codecs
    decoder = codecs.getincrementaldecoder("utf-8")("strict")
    buffer = ""
    async for chunk in chunks:
        # Slice each network chunk so the pending line is bounded before decoding.
        for offset in range(0, len(chunk), 8192):
            buffer += decoder.decode(chunk[offset:offset + 8192])
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                if len(line) > MAX_EVENT:
                    raise StreamError("Oversized SSE line")
                yield line.removesuffix("\r")
            if len(buffer) > MAX_EVENT:
                raise StreamError("Oversized SSE line")
    buffer += decoder.decode(b"", final=True)
    if buffer:
        yield buffer.removesuffix("\r")


def terminal_text(response: dict[str, Any]) -> str:
    if response.get("status") != "completed":
        raise StreamError("Response not completed")
    # Explicit final messages win over ambiguous messages from earlier tool rounds.
    if len(response.get("output", [])) > 256:
        raise StreamError("Too many terminal items")
    items = [i for i in response.get("output", []) if i.get("type") == "message"
             and i.get("role") == "assistant" and i.get("phase") in (None, "final_answer")]
    final = [i for i in items if i.get("phase") == "final_answer"]
    if final:
        items = final
    elif items:
        # Old Hermes lacks phase; only its last terminal assistant message is spoken.
        items = items[-1:]
    text = "".join(p["text"] for i in items for p in i.get("content", [])
                   if p.get("type") == "output_text")
    if not text.strip() or len(text) > MAX_TEXT:
        raise StreamError("Invalid terminal text")
    return text


class ResponseStream:
    def __init__(self, sink: TextSink) -> None:
        self.sink = sink
        self.items: dict[int, dict[str, Any]] = {}
        self.deltas: dict[tuple[int, int], str] = {}
        self.done_text: dict[tuple[int, int], str] = {}
        self.emitted = ""
        self.completed: dict[str, Any] | None = None
        self.sequence = -1
        self.total_text = 0
        self.event_count = 0

    async def feed(self, event: dict[str, Any]) -> None:
        if self.completed is not None:
            raise StreamError("Event after completion")
        self.event_count += 1
        if self.event_count > 20000:
            raise StreamError("Too many stream events")
        for field, limit in (("output_index", 256), ("content_index", 64)):
            if field in event and (type(event[field]) is not int or not 0 <= event[field] < limit):
                raise StreamError("Invalid stream index")
        seq = event.get("sequence_number")
        if seq is not None:
            if not isinstance(seq, int) or seq <= self.sequence:
                raise StreamError("Invalid event sequence")
            self.sequence = seq
        kind = event.get("type")
        if kind in ("response.failed", "response.incomplete", "error"):
            raise StreamError("Upstream stream failed")
        if kind in ("response.output_item.added", "response.output_item.done"):
            index = event["output_index"]
            item = event["item"]
            previous = self.items.get(index)
            if kind.endswith("added") and previous is not None:
                raise StreamError("Duplicate output item")
            if previous is not None and any(previous.get(k) != item.get(k) for k in ("id", "type", "role", "phase")):
                raise StreamError("Output classification changed")
            if len(self.items) >= 256 and index not in self.items:
                raise StreamError("Too many output items")
            self.items[index] = item
        elif kind == "response.output_text.delta":
            key = event["output_index"], event.get("content_index", 0)
            delta = event["delta"]
            if not isinstance(delta, str):
                raise StreamError("Invalid text delta")
            self.total_text += len(delta)
            if self.total_text > MAX_TEXT:
                raise StreamError("Oversized response")
            self.deltas[key] = self.deltas.get(key, "") + delta
            item = self.items.get(key[0])
            if item is None:
                raise StreamError("Delta without output item")
            if event.get("item_id") is not None and item.get("id") != event["item_id"]:
                raise StreamError("Delta item mismatch")
            if item.get("type") == "message" and item.get("role") == "assistant" and item.get("phase") == "final_answer":
                self.emitted += delta
                await self.sink(delta)
        elif kind == "response.output_text.done":
            key = event["output_index"], event.get("content_index", 0)
            text = event.get("text")
            if key[0] not in self.items or not isinstance(text, str) or len(text) > MAX_TEXT or key in self.done_text:
                raise StreamError("Invalid text completion")
            if key in self.deltas and self.deltas[key] != text:
                raise StreamError("Text reconstruction mismatch")
            self.done_text[key] = text
        elif kind == "response.completed":
            response = event["response"]
            text = terminal_text(response)
            output = response.get("output", [])
            text_keys = self.deltas.keys() | self.done_text.keys()
            if any(index >= len(output) for index, _ in text_keys):
                raise StreamError("Missing terminal output item")
            for index, item in enumerate(output):
                if any(content_index >= len(item.get("content", [])) for idx, content_index in text_keys if idx == index):
                    raise StreamError("Missing terminal content part")
                previous = self.items.get(index)
                if previous is not None and any(previous.get(k) != item.get(k) for k in ("id", "type", "role", "phase")):
                    raise StreamError("Terminal classification changed")
                for content_index, part in enumerate(item.get("content", [])):
                    key = index, content_index
                    if key in self.deltas and self.deltas[key] != part.get("text"):
                        raise StreamError("Terminal reconstruction mismatch")
                    if key in self.done_text and self.done_text[key] != part.get("text"):
                        raise StreamError("Completed text differs from terminal")
            if not text.startswith(self.emitted):
                raise StreamError("Spoken text differs from terminal response")
            rest = text[len(self.emitted):]
            if rest:
                await self.sink(rest)
            self.completed = response
