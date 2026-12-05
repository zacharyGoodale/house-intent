"""Production decoder acceptance against captured shapes and malformed lifecycles."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from house_intent.hermes_streaming import HermesResponseStream, ThinkCleaner
from house_intent.streaming import MAX_TEXT, StreamError

DATA = Path(__file__).resolve().parents[2] / "tests/fixtures/hermes"
CASES = json.loads((DATA / "relaxed-hermes-fixtures.json").read_text())["cases"]


async def decode(events):
    chunks = []
    async def sink(text):
        chunks.append(text)
    parser = HermesResponseStream(sink)
    error = None
    try:
        for event in events:
            if event["type"] == "probe.cancel":
                raise StreamError("Cancelled")
            await parser.feed(event)
        if parser.completed is None:
            raise StreamError("Truncated")
    except StreamError as exc:
        error = exc
    assert parser.emitted == "".join(chunks)
    return parser, error


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
async def test_host_fixture(case):
    parser, error = await decode(case["events"])
    assert parser.emitted == case["expected"]["transcript"]
    assert (parser.completed is not None) == case["expected"]["completed"]
    assert (error is None) == case["expected"]["completed"]


@pytest.mark.asyncio
async def test_all_six_live_captures():
    runs = json.loads((DATA / "relaxed-hermes-live-2026-10-04.json").read_text())["runs"]
    for run in runs:
        parser, error = await decode(run["events"])
        assert error is None
        assert parser.emitted == run["relaxed_oracle"]["transcript"]
        assert parser.completed == run["events"][-1]["response"]


@pytest.mark.parametrize("tag", ["<think>", '<think role="analysis">', "<THINK>"])
def test_cleaner_every_split(tag):
    text = f"Before. {tag}Private.</think>After."
    for split in range(len(text) + 1):
        cleaner = ThinkCleaner()
        assert cleaner.feed(text[:split]) + cleaner.feed(text[split:]) + cleaner.feed("", True) == "Before. After."


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", ["explicit_id", "role", "phase", "missing_item_done", "missing_text_done", "bad_done_id", "delta_after_done", "oversize", "bad_index"])
async def test_invalid_source_or_terminal(mutation):
    events = deepcopy(CASES[0]["events"])
    if mutation == "explicit_id":
        events[-1]["response"]["output"][0]["id"] = "wrong"
    elif mutation in ("role", "phase"):
        events[-1]["response"]["output"][0][mutation] = "wrong"
    elif mutation == "missing_item_done":
        del events[3]
    elif mutation == "missing_text_done":
        del events[2]
    elif mutation == "bad_done_id":
        events[2]["item_id"] = "wrong"
    elif mutation == "delta_after_done":
        events.insert(3, {**events[1], "sequence_number": 2.5})
    elif mutation == "oversize":
        events[1]["delta"] = "x" * (MAX_TEXT + 1)
    else:
        events[1]["output_index"] = True
    parser, error = await decode(events)
    assert error is not None
    assert parser.completed is None


@pytest.mark.asyncio
async def test_completed_commentary_alone_is_bounded():
    events = deepcopy(next(c for c in CASES if c["name"] == "separate_commentary")["events"])
    events[0]["item"]["content"][0]["text"] = "x" * (MAX_TEXT + 1)
    parser, error = await decode(events)
    assert error is not None
    assert parser.emitted == ""


def tool_turn():
    events = deepcopy(next(c for c in CASES if c["name"] == "legacy_text_delayed_tool")["events"])
    args = json.dumps({"query": "q" * 501, "safe": "unchanged"})
    result = [{"type": "input_text", "text": "r" * 1001}, {"type": "input_text", "text": "second"}]
    for event in events:
        item = event.get("item", {})
        if item.get("type") == "function_call":
            item.update(name="synthetic", arguments=args)
        if item.get("type") == "function_call_output":
            item["output"] = deepcopy(result)
    for item in events[-1]["response"]["output"]:
        if item["type"] == "function_call":
            item.update(name="synthetic", arguments=json.dumps({"query": "[501 chars — truncated for response.completed]", "safe": "unchanged"}))
        if item["type"] == "function_call_output":
            item["output"] = [{"type": "input_text", "text": "r" * 500 + "...[501 more chars]"}]
    return events


@pytest.mark.asyncio
async def test_exact_deployed_tool_trimming():
    parser, error = await decode(tool_turn())
    assert error is None
    assert "qqq" not in parser.emitted and "rrr" not in parser.emitted


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["name", "call_id", "arguments", "output"])
async def test_tool_change_is_not_trimming(field):
    events = tool_turn()
    item = next(i for i in events[-1]["response"]["output"] if i["type"] == ("function_call_output" if field == "output" else "function_call"))
    item[field] = "changed"
    parser, error = await decode(events)
    assert error is not None
    assert parser.completed is None


@pytest.mark.asyncio
async def test_content_lifecycle():
    events = deepcopy(CASES[0]["events"])
    events.insert(1, dict(type="response.content_part.added", output_index=0, content_index=0, item_id="item_1", part=dict(type="output_text", text="")))
    events.insert(4, dict(type="response.content_part.done", output_index=0, content_index=0, item_id="item_1", part=dict(type="output_text", text="Water freezes.")))
    for i, event in enumerate(events):
        event["sequence_number"] = i
    _, error = await decode(events)
    assert error is None
    events[4]["part"]["text"] = "changed"
    _, error = await decode(events)
    assert error is not None


@pytest.mark.asyncio
async def test_idless_arbitrary_reordering_fails():
    events = deepcopy(next(c for c in CASES if c["name"] == "interleaved_reordered")["events"])
    for item in events[-1]["response"]["output"]:
        item.pop("id")
    parser, error = await decode(events)
    assert error is not None
    assert parser.completed is None


def test_nested_think_and_ordinary_tag_names():
    text = '<think>outer<think role="analysis">inner</think>outersecret</think>Visible.'
    for split in range(len(text) + 1):
        cleaner = ThinkCleaner()
        assert cleaner.feed(text[:split]) + cleaner.feed(text[split:]) + cleaner.feed("", True) == "Visible."
    cleaner = ThinkCleaner()
    assert cleaner.feed("<thinking>Literal.</thinking> <thinkable>Literal.</thinkable>", True) == "<thinking>Literal.</thinking> <thinkable>Literal.</thinkable>"


@pytest.mark.asyncio
async def test_response_identity_cannot_change():
    events = deepcopy(CASES[0]["events"])
    events.insert(0, dict(type="response.created", response=dict(id="response_1", status="in_progress", output=[])))
    events[-1]["response"]["id"] = "response_2"
    parser, error = await decode(events)
    assert error is not None
    assert parser.completed is None


@pytest.mark.asyncio
async def test_nullable_phase():
    events = deepcopy(CASES[0]["events"])
    for event in events:
        if "item" in event:
            event["item"]["phase"] = None
    events[-1]["response"]["output"][0]["phase"] = None
    parser, error = await decode(events)
    assert error is None
    assert parser.emitted == "Water freezes."


def separate_texts(first, second):
    events = deepcopy(next(c for c in CASES if c["name"] == "separate_commentary")["events"])
    def replace(value):
        if isinstance(value, dict):
            return {k: replace(v) for k, v in value.items()}
        if isinstance(value, list):
            return [replace(v) for v in value]
        if value == "I will check. ":
            return first
        if value == "Water freezes.":
            return second
        return value
    return replace(events)


@pytest.mark.asyncio
@pytest.mark.parametrize("first,second,expected", [
    ("Checking.", "Done.", "Checking. Done."),
    ("Again.", "Again.", "Again. Again."),
    ("Checking. ", "Done.", "Checking. Done."),
    ("Checking.", " Done.", "Checking. Done."),
    ("<think>Private.</think>", "Done.", "Done."),
])
async def test_distinct_source_spacing(first, second, expected):
    parser, error = await decode(separate_texts(first, second))
    assert error is None
    assert parser.emitted == expected


@pytest.mark.asyncio
async def test_ineligible_source_adds_no_separator():
    events = separate_texts("Private.", "Done.")
    for event in events:
        if event.get("output_index") == 0:
            event["item"]["phase"] = "analysis"
    events[-1]["response"]["output"][0]["phase"] = "analysis"
    parser, error = await decode(events)
    assert error is None
    assert parser.emitted == "Done."


@pytest.mark.asyncio
async def test_source_separator_counts_toward_limit():
    parser, error = await decode(separate_texts("x" * (MAX_TEXT - 1), "y"))
    assert error is not None
    assert parser.emitted == "x" * (MAX_TEXT - 1)


@pytest.mark.parametrize("tail", ["<", "<t", "<thi", "</thi"])
def test_final_benign_prefix_is_preserved(tail):
    cleaner = ThinkCleaner()
    assert cleaner.feed("Visible" + tail) + cleaner.feed("", True) == "Visible" + tail
    cleaner = ThinkCleaner()
    assert cleaner.feed("<think>Private" + tail) + cleaner.feed("", True) == ""


def test_unclosed_attribute_opener_stays_hidden():
    cleaner = ThinkCleaner()
    assert cleaner.feed('Visible<think reason="unfinished') + cleaner.feed("", True) == "Visible"


@pytest.mark.asyncio
async def test_exact_named_hermes_status_is_not_speech():
    events = deepcopy(CASES[0]["events"])
    events.insert(2, {"_sse_event": "hermes.status", "kind": "provider_wait", "text": "Private status text"})
    parser, error = await decode_status_events(events)
    assert error is None
    assert parser.emitted == "Water freezes."


async def decode_status_events(events):
    async def sink(text):
        pass
    parser = HermesResponseStream(sink)
    error = None
    try:
        for event in events:
            await parser.feed(event)
    except StreamError as exc:
        error = exc
    return parser, error


@pytest.mark.asyncio
@pytest.mark.parametrize("event", [
    {"kind": "provider_wait", "text": "status"},
    {"_sse_event": "hermes.status", "kind": "provider_wait", "text": "status", "type": "other"},
    {"_sse_event": "hermes.status", "kind": 1, "text": "status"},
    {"_sse_event": "hermes.status", "kind": "provider_wait", "text": []},
    {"_sse_event": "other", "kind": "provider_wait", "text": "status"},
])
async def test_typeless_or_malformed_status_rejected(event):
    _, error = await decode_status_events([event])
    assert error is not None
