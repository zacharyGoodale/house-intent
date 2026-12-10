"""Opt-in decoder for the deployed Hermes Responses helper, never shared with Luna.

Raw source text is validated independently of the cleaned, delivery-order speech.
The terminal compatibility is limited to omitted IDs and the helper's final message
relocation; neither an explicit identity nor a changed classification is repaired.
"""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any

from house_intent.speech_text import SpeechTextCleaner
from house_intent.streaming import MAX_EVENT, MAX_TEXT, StreamError, TextSink


class ThinkCleaner:
    """Bounded per-source scanner: incomplete and nested tags stay private."""

    def __init__(self) -> None:
        self.pending = ""
        self.depth = 0

    def feed(self, text: str, final: bool = False) -> str:
        self.pending += text
        out: list[str] = []
        while self.pending:
            lower = self.pending.lower()
            if lower.startswith("</think>"):
                self.pending = self.pending[8:]
                self.depth = max(0, self.depth - 1)
            elif lower.startswith("<think") and (len(lower) == 6 or lower[6] == ">" or lower[6].isspace()):
                # Attribute-bearing openers are withheld until the entire tag arrives.
                end = lower.find(">")
                if end < 0:
                    if final:
                        self.pending = ""
                    break
                self.pending = self.pending[end + 1:]
                self.depth += 1
                if self.depth > 16:
                    raise StreamError("Excessive think nesting")
            elif any(tag.startswith(lower) for tag in ("<think", "</think>")):
                if final:
                    if not self.depth:
                        out.append(self.pending)
                    self.pending = ""
                break
            else:
                char, self.pending = self.pending[0], self.pending[1:]
                if not self.depth:
                    out.append(char)
        return "".join(out)


def _eligible(item: dict[str, Any]) -> bool:
    return (item.get("type") == "message" and item.get("role") == "assistant"
            and item.get("phase") in (None, "commentary", "final_answer"))


def _item(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or not isinstance(value.get("type"), str):
        raise StreamError("Invalid output item")
    for key in ("id", "call_id", "role", "phase"):
        if key in value and not (key == "phase" and value[key] is None) and (not isinstance(value[key], str) or not value[key]):
            raise StreamError("Invalid output identity")
    if value["type"] not in ("message", "function_call", "function_call_output", "reasoning"):
        raise StreamError("Unsupported output item")
    if value["type"] == "message" and not isinstance(value.get("role"), str):
        raise StreamError("Missing message role")
    if value["type"] in ("function_call", "function_call_output") and not value.get("call_id"):
        raise StreamError("Missing tool call identity")
    content = value.get("content", [])
    if not isinstance(content, list) or len(content) > 64:
        raise StreamError("Invalid output content")
    for part in content:
        if not isinstance(part, dict) or not isinstance(part.get("type"), str):
            raise StreamError("Invalid content part")
        if part["type"] == "output_text" and not isinstance(part.get("text"), str):
            raise StreamError("Invalid output text")
    # Retain only fields the helper uses, avoiding unbounded arbitrary metadata.
    fields = ("id", "type", "role", "phase", "call_id", "name", "arguments", "output",
              "content", "summary", "status")
    return deepcopy({k: value[k] for k in fields if k in value})


def _signature(item: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(item.get(k) for k in ("type", "role", "phase", "call_id"))


def _legacy_payload(item: dict[str, Any]) -> dict[str, Any]:
    """Exact deployed _trim_tool_items rules; tool payloads never enter speech."""
    item = deepcopy(item)
    if item["type"] == "function_call" and "arguments" in item:
        try:
            raw = item["arguments"]
            args = json.loads(raw) if isinstance(raw, str) else raw
            if isinstance(args, dict):
                for key in ("content", "query", "pattern", "old_string", "new_string"):
                    if isinstance(args.get(key), str) and len(args[key]) > 500:
                        args[key] = f"[{len(args[key])} chars — truncated for response.completed]"
                item["arguments"] = json.dumps(args)
        except (ValueError, TypeError):
            pass
    elif item["type"] == "function_call_output":
        output = item.get("output", [])
        if isinstance(output, list) and output and isinstance(output[0], dict):
            first = output[0]
            text = first.get("text", "")
            if first.get("type") == "input_text" and isinstance(text, str) and len(text) > 1000:
                first["text"] = text[:500] + f"...[{len(text) - 500} more chars]"
                item["output"] = [first]
    return item


def _payload(item: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if k not in ("id", "status")}


class HermesResponseStream:
    def __init__(self, sink: TextSink) -> None:
        self.sink = sink
        self.items: dict[int, dict[str, Any]] = {}
        self.finished: set[int] = set()
        self.raw: dict[tuple[int, int], str] = {}
        self.text_done: set[tuple[int, int]] = set()
        self.parts: dict[tuple[int, int], str] = {}
        self.parts_done: set[tuple[int, int]] = set()
        self.cleaners: dict[tuple[int, int], tuple[ThinkCleaner, SpeechTextCleaner]] = {}
        self.emitted = ""
        self.last_source: tuple[int, int] | None = None
        self.completed: dict[str, Any] | None = None
        self.sequence = -1
        self.seen: dict[int, bytes] = {}
        self.response_id: str | None = None
        self.created = False
        self.event_count = 0
        self.total_text = 0

    def _remember(self, key: tuple[int, int], text: str) -> None:
        self.total_text += len(text)
        if self.total_text > MAX_TEXT:
            raise StreamError("Oversized response")
        self.raw[key] = self.raw.get(key, "") + text

    async def _emit(self, key: tuple[int, int], text: str, final: bool = False) -> None:
        if _eligible(self.items[key[0]]):
            think, speech = self.cleaners.setdefault(key, (ThinkCleaner(), SpeechTextCleaner()))
            clean = speech.feed(think.feed(text, final), final)
            if clean:
                if self.emitted and self.last_source != key and not self.emitted[-1].isspace() and not clean[0].isspace():
                    clean = " " + clean
                if len(self.emitted) + len(clean) > MAX_TEXT:
                    raise StreamError("Oversized spoken transcript")
                await self.sink(clean)
                self.emitted += clean
                self.last_source = key

    def _source(self, event: dict[str, Any]) -> tuple[int, int]:
        key = event["output_index"], event.get("content_index", 0)
        item = self.items.get(key[0])
        if item is None or item["type"] != "message":
            raise StreamError("Text without message item")
        if "item_id" in event and event["item_id"] != item.get("id"):
            raise StreamError("Text item mismatch")
        if key[0] in self.finished:
            raise StreamError("Text after item completion")
        return key

    async def _content(self, index: int, item: dict[str, Any]) -> None:
        content = item.get("content", [])
        keys = {key for key in self.raw.keys() | self.parts.keys() if key[0] == index}
        for key in keys:
            if key[1] >= len(content) or (key in self.parts and content[key[1]]["type"] != self.parts[key]) or (key in self.raw and content[key[1]]["type"] != "output_text"):
                raise StreamError("Missing completed content part")
            if key in self.raw and self.raw[key] != content[key[1]].get("text"):
                raise StreamError("Item reconstruction mismatch")
        for ci, part in enumerate(content):
            if part["type"] != "output_text":
                continue
            key = index, ci
            if key not in self.raw:
                self._remember(key, part["text"])
                await self._emit(key, part["text"])
                self.text_done.add(key)
            elif key not in self.text_done:
                raise StreamError("Missing text completion")
            await self._emit(key, "", final=True)

    async def feed(self, event: dict[str, Any]) -> None:
        if self.completed is not None:
            raise StreamError("Event after completion")
        self.event_count += 1
        if self.event_count > 20000:
            raise StreamError("Too many stream events")
        if not isinstance(event, dict):
            raise StreamError("Invalid event")
        encoded = json.dumps({k: v for k, v in event.items() if k != "elapsed_ms"}, sort_keys=True).encode()
        if len(encoded) > MAX_EVENT:
            raise StreamError("Oversized stream event")
        if event.get("_sse_event") == "hermes.status":
            # The deployed helper's named status frame has no Responses type/seq.
            # It is transport lifecycle text, never assistant speech.
            if set(event) != {"_sse_event", "kind", "text"} or not all(isinstance(event[k], str) for k in ("kind", "text")):
                raise StreamError("Invalid Hermes status event")
            return
        for field, limit in (("output_index", 256), ("content_index", 64), ("summary_index", 64)):
            if field in event and (type(event[field]) is not int or not 0 <= event[field] < limit):
                raise StreamError("Invalid stream index")
        seq = event.get("sequence_number")
        if seq is not None:
            if type(seq) is not int or seq < 0:
                raise StreamError("Invalid event sequence")
            fingerprint = hashlib.sha256(encoded).digest()
            if seq in self.seen and self.seen[seq] == fingerprint:
                return
            if seq <= self.sequence:
                raise StreamError("Invalid event sequence")
            self.seen[seq], self.sequence = fingerprint, seq
        kind = event.get("type")
        if not isinstance(kind, str):
            raise StreamError("Invalid event type")
        if kind.startswith(("response.output_item.", "response.output_text.", "response.content_part.")) and "output_index" not in event:
            raise StreamError("Missing output index")
        if "item_id" in event:
            source = self.items.get(event.get("output_index"))
            if source is None or event["item_id"] != source.get("id"):
                raise StreamError("Event item mismatch")
        if kind == "response.created":
            if self.created:
                raise StreamError("Duplicate response creation")
            response = event.get("response")
            if not isinstance(response, dict):
                raise StreamError("Invalid response creation")
            self.created = True
            self.response_id = response.get("id")
            if self.response_id is not None and (not isinstance(self.response_id, str) or not self.response_id):
                raise StreamError("Invalid response identity")
        if kind in ("response.in_progress", "response.completed", "response.failed", "response.incomplete") and self.response_id is not None:
            response = event.get("response")
            if not isinstance(response, dict) or response.get("id") != self.response_id:
                raise StreamError("Response identity changed")
        if kind in ("response.failed", "response.incomplete", "error"):
            raise StreamError("Upstream stream failed")
        if kind in ("response.output_item.added", "response.output_item.done"):
            index, item = event["output_index"], _item(event.get("item"))
            previous = self.items.get(index)
            if kind.endswith("added"):
                if previous is not None or index != len(self.items):
                    raise StreamError("Duplicate or noncontiguous output item")
                if not item.get("id") or any(old.get("id") == item["id"] for old in self.items.values()):
                    raise StreamError("Duplicate or missing output identity")
                self.items[index] = item
                if item.get("status") == "completed":
                    await self._content(index, item)
                elif any(p.get("text") for p in item.get("content", [])):
                    raise StreamError("Populated incomplete output item")
            else:
                if previous is None or index in self.finished:
                    raise StreamError("Invalid item completion")
                if any(previous.get(k) != item.get(k) for k in ("id", "type", "role", "phase", "call_id")):
                    raise StreamError("Output classification changed")
                if item.get("status") != "completed":
                    raise StreamError("Output item not completed")
                if previous["type"] != "message" and _payload(previous) != _payload(item):
                    # Reasoning summary is built at completion; no speech derives from it.
                    if previous["type"] != "reasoning" or any(previous.get(k) != item.get(k) for k in ("name", "arguments", "output")):
                        raise StreamError("Output payload changed")
                await self._content(index, item)
                self.items[index] = item
                self.finished.add(index)
            if sum(len(json.dumps(i)) for i in self.items.values()) > MAX_EVENT * 4:
                raise StreamError("Oversized retained output")
        elif kind in ("response.output_text.delta", "response.output_text.done"):
            key = self._source(event)
            text = event.get("delta" if kind.endswith("delta") else "text")
            if not isinstance(text, str) or len(text) > MAX_TEXT or key in self.text_done:
                raise StreamError("Invalid text completion or delta")
            if key in self.parts and self.parts[key] != "output_text":
                raise StreamError("Text content classification changed")
            if kind.endswith("delta"):
                self._remember(key, text)
                await self._emit(key, text)
            else:
                if key in self.raw and self.raw[key] != text:
                    raise StreamError("Text reconstruction mismatch")
                if key not in self.raw:
                    self._remember(key, text)
                    await self._emit(key, text)
                self.text_done.add(key)
                await self._emit(key, "", final=True)
        elif kind in ("response.content_part.added", "response.content_part.done"):
            key = self._source(event)
            part = event.get("part")
            if not isinstance(part, dict) or not isinstance(part.get("type"), str):
                raise StreamError("Invalid content part")
            if kind.endswith("added"):
                if key in self.parts or key in self.raw:
                    raise StreamError("Duplicate content part")
                self.parts[key] = part["type"]
                if part.get("text", "") != "":
                    raise StreamError("Populated initial content part")
            else:
                if key not in self.parts or key in self.parts_done or self.parts[key] != part["type"]:
                    raise StreamError("Content classification changed")
                if part["type"] == "output_text" and (key not in self.text_done or part.get("text") != self.raw[key]):
                    raise StreamError("Content completion mismatch")
                self.parts_done.add(key)
        elif kind == "response.completed":
            response = event.get("response")
            if not isinstance(response, dict) or response.get("status") != "completed":
                raise StreamError("Response not completed")
            output = response.get("output")
            if not isinstance(output, list) or len(output) != len(self.items) or len(output) > 256:
                raise StreamError("Missing terminal output item")
            if self.finished != self.items.keys() or self.parts.keys() != self.parts_done:
                raise StreamError("Incomplete output lifecycle")
            remaining = dict(self.items)
            mapping: list[int] = []
            legacy = False
            for value in output:
                terminal = _item(value)
                if terminal.get("status") not in (None, "completed"):
                    raise StreamError("Terminal item not completed")
                if "id" in terminal:
                    candidates = [i for i, old in remaining.items() if old["id"] == terminal["id"]]
                else:
                    if terminal["type"] not in ("message", "function_call", "function_call_output"):
                        raise StreamError("Unsupported omitted terminal identity")
                    legacy = True
                    candidates = [i for i, old in remaining.items() if _signature(old) == _signature(terminal)
                                  and _payload(_legacy_payload(old)) == _payload(terminal)]
                if len(candidates) != 1:
                    raise StreamError("Ambiguous or changed terminal identity")
                index = candidates[0]
                old = remaining.pop(index)
                if _signature(old) != _signature(terminal) or (_payload(old) != _payload(terminal)
                        and _payload(_legacy_payload(old)) != _payload(terminal)):
                    raise StreamError("Terminal reconstruction mismatch")
                mapping.append(index)
            # IDs can order explicit items. ID-less legacy helper retains every other
            # item's order and only moves its one missing-phase ordinary message last.
            if legacy and mapping != list(self.items):
                ordinary = [i for i, old in self.items.items() if old["type"] == "message"
                            and old.get("role") == "assistant" and old.get("phase") is None]
                if len(ordinary) != 1 or mapping != [i for i in self.items if i != ordinary[0]] + ordinary:
                    raise StreamError("Unsupported legacy terminal ordering")
            self.completed = response
