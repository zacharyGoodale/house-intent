"""Minimal scrollback-native terminal interface for Core.

Visual tokens and copy discipline follow DESIGN.md:
- Near-black surfaces, hairlines, and a 3-tier neutral text hierarchy.
- Semantic TrueColor accents used only for real routing and safety state.
- Scrollback-native output (no alternate screen buffer) with a prompt_toolkit
  composer, live slash-command picker, and on-demand Jev/safety trace drawer.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import shutil
import sys
import textwrap
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from house_intent.models import Outcome, Result, ServiceCall

# ---------------------------------------------------------------------------
# DESIGN.md palette & ANSI styling
# ---------------------------------------------------------------------------

HEX_TEXT = "#fafafa"
HEX_SECONDARY = "#a1a1aa"
HEX_MUTED = "#71717a"
HEX_DIM = "#52525b"
HEX_HAIRLINE = "#27272a"
HEX_SURFACE = "#0d0d13"
HEX_SURFACE_ACTIVE = "#181822"

HEX_EMERALD = "#34d399"
HEX_ROSE = "#fb7185"
HEX_AMBER = "#fbbf24"
HEX_CYAN = "#38bdf8"
HEX_INDIGO = "#818cf8"
HEX_VIOLET = "#c084fc"

RESET = "\x1b[0m"
BOLD = "\x1b[1m"
SYNC_START = "\x1b[?2026h"
SYNC_END = "\x1b[?2026l"

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

_PRIORITY_CHOICES = (
    "intent",
    "device_type",
    "scope",
    "target",
    "scene",
    "light_action",
    "temperature_action",
    "cover_action",
    "media_action",
    "switch_action",
    "query_attribute",
    "calendar_whose",
    "calendar_when",
    "calendar_ask",
    "weather_when",
    "play_span",
    "content_type",
    "color",
    "level_word",
    "clarify_pick",
)

_KEY_NOULS = frozenset({"security", "needs_llm", "clarify_affirm", "whole_home", "unknown_room"})


def _hex_fg(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"\x1b[38;2;{r};{g};{b}m"


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def _supports_color(stream: Any = None) -> bool:
    if os.environ.get("NO_COLOR") is not None:
        return False
    if os.environ.get("TERM", "").lower() == "dumb":
        return False
    target = stream if stream is not None else sys.stdout
    return bool(getattr(target, "isatty", lambda: False)())


def _terminal_width(max_width: int = 92) -> int:
    cols = shutil.get_terminal_size(fallback=(88, 24)).columns
    return max(44, min(cols, max_width))


@dataclass(frozen=True)
class Theme:
    color: bool = True

    def paint(self, text: str, hex_color: str | None = None, *, bold: bool = False) -> str:
        if not self.color or not text:
            return text
        prefix = (BOLD if bold else "") + (_hex_fg(hex_color) if hex_color else "")
        return f"{prefix}{text}{RESET}" if prefix else text

    def text(self, s: str, *, bold: bool = False) -> str:
        return self.paint(s, HEX_TEXT, bold=bold)

    def secondary(self, s: str) -> str:
        return self.paint(s, HEX_SECONDARY)

    def muted(self, s: str) -> str:
        return self.paint(s, HEX_MUTED)

    def hairline(self, s: str) -> str:
        return self.paint(s, HEX_HAIRLINE)

    def outcome_color(self, outcome: Outcome | str) -> str:
        val = str(outcome)
        if val == Outcome.EXECUTED:
            return HEX_EMERALD
        if val == Outcome.CLARIFY:
            return HEX_AMBER
        if val in (Outcome.REFUSED, Outcome.ERROR):
            return HEX_ROSE
        if val == Outcome.ANSWERED:
            return HEX_INDIGO
        return HEX_MUTED


class CommandCore(Protocol):
    async def handle(self, text: str, speaker_area: str | None = None, session_id: str | None = None,
                     person: str | None = None) -> Result: ...


# ---------------------------------------------------------------------------
# Plain-text formatter (kept intact for non-interactive mode and unit tests)
# ---------------------------------------------------------------------------

def format_result(result: Result) -> list[str]:
    lines = [f"[{result.outcome}] {result.reply}"]
    if result.debug.luna:
        trace = result.debug.luna
        label = " • Hermes unavailable, used Luna" if trace.error else ""
        lines.append(f"  {trace.model} • {trace.latency_ms:.0f} ms{label}")
    lines.extend(f"  ✓ {call.describe()}" for call in result.service_calls)
    if result.clarify_options:
        lines.append(f"  Options: {', '.join(result.clarify_options)}")
    if result.debug.failed_calls:
        lines.append("  Some Home Assistant calls failed; see the request log for details.")
    return lines


# ---------------------------------------------------------------------------
# Styled pure renderers (scrollback-native, DESIGN.md tokens)
# ---------------------------------------------------------------------------

def _wrap_gutter(text: str, *, gutter: str, cont_gutter: str | None = None, width: int,
                 style_fn: Callable[[str], str]) -> list[str]:
    usable = max(24, width - 2)
    lines: list[str] = []
    first = True
    for para in (text or "").splitlines() or [""]:
        wrapped = textwrap.wrap(para, width=usable, break_long_words=False, break_on_hyphens=False) or [""]
        for chunk in wrapped:
            prefix = gutter if first else (cont_gutter if cont_gutter is not None else gutter)
            lines.append(f"{prefix}{style_fn(chunk)}")
            first = False
    return lines


def _format_service_call(call: ServiceCall, theme: Theme, width: int) -> list[str]:
    bar = theme.hairline("│ ")
    svc_raw = f"{call.domain}.{call.service}"
    svc = theme.paint(svc_raw, HEX_EMERALD)
    entities_raw = ", ".join(call.entity_ids)
    raw_data = json.dumps(dict(call.data), sort_keys=True, ensure_ascii=False) if call.data else ""

    parts_raw = [p for p in (svc_raw, entities_raw, raw_data) if p]
    single_len = 2 + len("  ".join(parts_raw))
    if single_len <= width:
        styled_parts = [svc]
        if entities_raw:
            styled_parts.append(theme.text(entities_raw))
        if raw_data:
            styled_parts.append(theme.muted(raw_data))
        return [f"{bar}{'  '.join(styled_parts)}"]

    out: list[str] = []
    if entities_raw:
        # Wrap entity list cleanly beneath or beside service name
        if len(svc_raw) + len(entities_raw) + 4 <= width:
            out.append(f"{bar}{svc}  {theme.text(entities_raw)}")
        else:
            out.append(f"{bar}{svc}")
            out.extend(_wrap_gutter(entities_raw, gutter=bar + "  ", width=width, style_fn=theme.text))
    else:
        out.append(f"{bar}{svc}")
    if raw_data:
        out.extend(_wrap_gutter(raw_data, gutter=bar + "  ", width=width, style_fn=theme.muted))
    return out


def _telemetry_footer(result: Result, theme: Theme) -> str:
    d = result.debug
    bits: list[str] = []

    if d.luna:
        backend = "luna" if d.luna.error else "answers"
        bits.append(theme.paint(d.luna.model or backend, HEX_INDIGO))
        if d.luna.latency_ms > 0:
            bits.append(theme.muted(f"{d.luna.latency_ms:.0f} ms"))
        if d.luna.error:
            bits.append(theme.paint("hermes unavailable, used luna", HEX_AMBER))
    else:
        if d.route:
            route_color = HEX_ROSE if result.outcome in (Outcome.REFUSED, Outcome.ERROR) else (
                HEX_AMBER if result.outcome == Outcome.CLARIFY else HEX_MUTED
            )
            bits.append(theme.paint(d.route, route_color))
        if d.rule:
            bits.append(theme.muted(f"rule {d.rule}"))
        if d.confidence is not None:
            bits.append(theme.paint(f"p={d.confidence:.2f}", HEX_CYAN if d.confidence >= 0.8 else HEX_AMBER))
        if d.jev:
            tok = sum(j.input_tokens for j in d.jev)
            jev_ms = sum(j.latency_ms for j in d.jev)
            if tok > 0:
                bits.append(theme.muted(f"{tok} tok"))
            if jev_ms > 0:
                bits.append(theme.muted(f"{jev_ms:.0f} ms"))
        elif d.route == "pre_gate/lock":
            bits.append(theme.muted("0 tok"))

    total_ms = d.timings_ms.get("total")
    if total_ms and not d.jev and not d.luna:
        bits.append(theme.muted(f"{total_ms:.0f} ms"))

    cost = d.cost_usd.get("total", 0.0) if d.cost_usd else 0.0
    if cost > 0:
        bits.append(theme.muted(f"${cost:.6f}"))

    read_services = [f"{r.domain}.{r.service}" for r in d.reads if r.kind == "service" and r.service]
    if read_services:
        bits.append(theme.muted("read " + ", ".join(read_services)))

    if not bits:
        bits.append(theme.muted(str(result.outcome)))
    return "  " + "  ".join(bits)


def _extract_top_signals(result: Result) -> tuple[list[tuple[str, str, float]], list[tuple[str, float]]]:
    if not result.debug.jev:
        return [], []
    answers = result.debug.jev[-1].answers or {}
    choices: list[tuple[str, str, float]] = []
    nouls: list[tuple[str, float]] = []

    for qid in _PRIORITY_CHOICES:
        ans = answers.get(qid)
        if not isinstance(ans, dict) or "choice" not in ans:
            continue
        choice = str(ans["choice"])
        probs = ans.get("probabilities") or {}
        if choice == "none" and float(probs.get("none", 0.0)) >= 0.90 and qid not in ("intent", "target"):
            continue
        conf = float(ans.get("confidence", probs.get(choice, 0.0)))
        choices.append((qid, choice, conf))

    for qid, ans in answers.items():
        if not isinstance(ans, dict) or "p" not in ans:
            continue
        p = float(ans["p"])
        if p >= 0.25 or qid in _KEY_NOULS:
            nouls.append((qid, p))
    nouls.sort(key=lambda item: (-item[1], item[0]))
    return choices[:8], nouls[:6]


def _prob_bar(p: float, theme: Theme, *, bar_width: int = 16, threshold: float | None = None,
              color_p: float | None = None) -> str:
    clamped = max(0.0, min(1.0, p))
    ref = clamped if color_p is None else max(0.0, min(1.0, color_p))
    half_steps = round(clamped * bar_width * 2)
    full = half_steps // 2
    has_half = (half_steps % 2) == 1
    empty = bar_width - full - (1 if has_half else 0)
    color = HEX_EMERALD if (threshold is not None and ref >= threshold) else (
        HEX_CYAN if ref >= 0.75 else (HEX_AMBER if ref >= 0.45 else HEX_MUTED)
    )
    fill_str = "━" * full + ("╸" if has_half else "")
    return theme.paint(fill_str, color) + theme.hairline("─" * empty)


def _ease_out_cubic(t: float) -> float:
    c = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - c) ** 3


def render_trace(result: Result, *, theme: Theme, width: int, policy_act: float | None = None,
                 progress: float = 1.0) -> str:
    d = result.debug
    bar = theme.hairline("│ ")
    lines: list[str] = []

    choices, nouls = _extract_top_signals(result)
    if choices:
        bar_w = 14 if width >= 76 else 8
        stagger = 0.055
        max_stagger = min(0.35, stagger * max(0, len(choices) - 1))
        span = max(0.25, 1.0 - max_stagger)
        for idx, (qid, choice, conf) in enumerate(choices):
            if progress >= 1.0:
                eased = 1.0
            else:
                local = (progress - min(max_stagger, idx * stagger)) / span
                eased = _ease_out_cubic(local)
            shown_conf = conf * eased
            thr = policy_act if qid == "intent" else None
            qid_col = theme.muted(f"{qid:<16}")
            val_trimmed = choice if len(choice) <= 18 else choice[:17] + "…"
            val_col = theme.text(f"{val_trimmed:<18}")
            p_str = theme.paint(f"{shown_conf:4.2f}", HEX_CYAN if conf >= 0.8 else HEX_AMBER)
            thr_note = theme.muted(f"  act >= {thr:.2f}") if thr is not None else ""
            bar_str = _prob_bar(shown_conf, theme, bar_width=bar_w, threshold=thr, color_p=conf)
            lines.append(f"{bar}{qid_col} {val_col} {bar_str}  {p_str}{thr_note}")

    if nouls:
        noul_bits = [
            f"{theme.muted(qid)}={theme.paint(f'{p:.2f}', HEX_ROSE if qid == 'security' and p >= 0.5 else HEX_SECONDARY)}"
            for qid, p in nouls
        ]
        lines.append(f"{bar}{theme.muted('signals'.ljust(16))} " + "  ".join(noul_bits))

    # Safety verdict line
    pre_blocked = d.route == "pre_gate/lock"
    if pre_blocked:
        safety_bits = [theme.paint("pre_gate blocked (layer 1)", HEX_ROSE)]
    elif d.safety_violation or d.route.startswith("guard/"):
        safety_bits = [theme.paint("guard blocked (layer 3)", HEX_ROSE)]
    elif d.route == "security":
        safety_bits = [theme.paint("scope blocked (layer 2)", HEX_ROSE)]
    else:
        safety_bits = [theme.paint("pre_gate pass", HEX_EMERALD)]
        if result.service_calls:
            safety_bits.append(theme.paint(f"guard {len(result.service_calls)} call(s) ok", HEX_EMERALD))
        elif any(r.kind == "service" for r in d.reads):
            safety_bits.append(theme.paint("guard_read ok", HEX_EMERALD))
        else:
            safety_bits.append(theme.muted("0 writes"))
    lines.append(f"{bar}{theme.muted('safety'.ljust(16))} " + "  ".join(safety_bits))

    if d.jev:
        last_jev = d.jev[-1]
        if last_jev.error:
            lines.append(f"{bar}{theme.muted('jev error'.ljust(16))} {theme.paint(last_jev.error, HEX_ROSE)}")
        else:
            lines.append(
                f"{bar}{theme.muted('jev'.ljust(16))} "
                f"{theme.secondary(last_jev.model)}  "
                f"{theme.muted(f'{len(last_jev.question_ids)} questions')}  "
                f"{theme.muted(f'{last_jev.input_tokens} tok')}  "
                f"{theme.muted(f'{last_jev.latency_ms:.0f} ms')}"
            )

    return "\n".join(lines)


def _render_turn_body(result: Result, *, theme: Theme, width: int) -> list[str]:
    accent = theme.outcome_color(result.outcome)
    lead_gutter = theme.paint("┃ ", accent)
    hair_gutter = theme.hairline("│ ")

    lines: list[str] = []
    lines.extend(_wrap_gutter(result.reply, gutter=lead_gutter, width=width, style_fn=theme.text))

    for call in result.service_calls:
        lines.extend(_format_service_call(call, theme, width))

    if result.clarify_options:
        for idx, opt in enumerate(result.clarify_options, start=1):
            num = theme.paint(f"{idx}", HEX_AMBER, bold=True)
            lines.append(f"{hair_gutter}{num}  {theme.secondary(opt)}")
        hint = "Type a number, reply naturally, or /cancel"
        lines.append(f"{hair_gutter}{theme.muted(hint)}")

    if result.debug.failed_calls:
        lines.append(
            f"{theme.paint('│ ', HEX_ROSE)}"
            f"{theme.paint(f'{len(result.debug.failed_calls)} Home Assistant call(s) failed; check request log.', HEX_ROSE)}"
        )

    if result.debug.error and result.outcome == Outcome.ERROR:
        lines.extend(_wrap_gutter(result.debug.error, gutter=theme.paint("│ ", HEX_ROSE), width=width,
                                  style_fn=lambda s: theme.paint(s, HEX_ROSE)))
    return lines


def render_turn(result: Result, *, theme: Theme, width: int, show_trace: bool = False,
                policy_act: float | None = None, trace_progress: float = 1.0) -> str:
    lines = _render_turn_body(result, theme=theme, width=width)
    if show_trace:
        trace_block = render_trace(result, theme=theme, width=width, policy_act=policy_act, progress=trace_progress)
        if trace_block:
            lines.append(trace_block)
    lines.append(_telemetry_footer(result, theme))
    return "\n".join(lines)


def render_json(result: Result, *, theme: Theme, width: int) -> str:
    raw = json.dumps(result.to_dict(), indent=2, ensure_ascii=False)
    bar = theme.hairline("│ ")
    if not theme.color:
        return "\n".join(f"│ {line}" for line in raw.splitlines())
    out: list[str] = []
    key_re = re.compile(r'^(\s*)("[^"]+")(: )(.*)$')
    for line in raw.splitlines():
        m = key_re.match(line)
        if m:
            indent, key, sep, val = m.groups()
            val_stripped = val.rstrip(",")
            comma = "," if val.endswith(",") else ""
            if val_stripped.startswith('"'):
                colored_val = theme.paint(val_stripped, HEX_EMERALD)
            elif val_stripped in ("true", "false", "null"):
                colored_val = theme.paint(val_stripped, HEX_AMBER)
            elif re.fullmatch(r"-?\d+(\.\d+)?", val_stripped):
                colored_val = theme.paint(val_stripped, HEX_CYAN)
            else:
                colored_val = theme.muted(val_stripped)
            out.append(f"{bar}{indent}{theme.secondary(key)}{theme.muted(sep)}{colored_val}{theme.muted(comma)}")
        else:
            out.append(f"{bar}{theme.muted(line)}")
    return "\n".join(out)


def render_notice(message: str, *, tone: str = "muted", theme: Theme, width: int) -> str:
    color_map = {
        "ok": HEX_EMERALD,
        "warn": HEX_AMBER,
        "error": HEX_ROSE,
        "info": HEX_CYAN,
        "muted": HEX_MUTED,
    }
    color = color_map.get(tone, HEX_MUTED)
    gutter = theme.paint("│ ", color)
    style = (lambda s: theme.paint(s, color)) if tone in ("error", "warn") else theme.secondary
    return "\n".join(_wrap_gutter(message, gutter=gutter, width=width, style_fn=style))


def render_options_list(options: list[tuple[str, str, bool]], *, empty_hint: str | None = None,
                        usage_hint: str | None = None, theme: Theme) -> str:
    bar = theme.hairline("│ ")
    lines: list[str] = []
    for key, label, active in options:
        dot = theme.paint("●", HEX_EMERALD) if active else theme.hairline("○")
        key_str = theme.paint(f"{key:<18}", HEX_CYAN if active else HEX_TEXT, bold=active)
        label_str = theme.secondary(label) if label else ""
        lines.append(f"{bar}{dot} {key_str} {label_str}".rstrip())
    if empty_hint:
        lines.append(f"{bar}{theme.muted(empty_hint)}")
    if usage_hint:
        lines.append(f"{bar}{theme.muted(usage_hint)}")
    return "\n".join(lines)


def render_help(*, theme: Theme, width: int) -> str:
    rows = (
        ("/area [id|any]", "List or switch speaker area"),
        ("/person [id|none]", "List or switch speaker profile"),
        ("/trace [on|off|last]", "Toggle inline Jev probabilities and safety checks"),
        ("/json", "Print structured Result JSON for the last turn"),
        ("/entities [filter]", "List controllable in-scope entities"),
        ("/memory [forget id]", "List or forget visible remembered facts"),
        ("/cancel", "Clear any pending clarification or confirmation"),
        ("/clear", "Clear screen"),
        ("/quit", "Exit session"),
    )
    bar = theme.hairline("│ ")
    lines = [f"{bar}{theme.paint(f'{cmd:<22}', HEX_CYAN)} {theme.secondary(desc)}" for cmd, desc in rows]
    lines.append(f"{bar}{theme.muted('Shortcuts: Ctrl+T toggle trace   Ctrl+L clear   1-9 pick clarification')}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Session state, slash commands, and catalog introspection
# ---------------------------------------------------------------------------

@dataclass
class TuiState:
    ha_name: str = "real"
    area: str | None = None
    person: str | None = None
    fallback_name: str = "luna"
    session_id: str = "terminal"
    trace_mode: bool = True
    last_result: Result | None = None
    turn_count: int = 0
    pending_options: list[str] = field(default_factory=list)
    pending_kind: str | None = None


def _available_areas(core: Any) -> list[tuple[str, str]]:
    catalog = getattr(core, "catalog", None)
    areas = getattr(catalog, "areas", None)
    if not isinstance(areas, dict):
        return []
    return sorted(((aid, a.name) for aid, a in areas.items()), key=lambda item: item[0])


def _available_people(core: Any) -> list[tuple[str, str]]:
    settings = getattr(core, "settings", None)
    people = getattr(settings, "people", None)
    if not isinstance(people, dict):
        return []
    return sorted(((pid, p.name) for pid, p in people.items()), key=lambda item: item[0])


def _policy_act_threshold(core: Any) -> float | None:
    settings = getattr(core, "settings", None)
    policy = getattr(settings, "policy", None)
    return getattr(policy, "act", None)


def _sync_pending_from_core(core: Any, state: TuiState) -> None:
    sessions = getattr(core, "sessions", None)
    if sessions is None:
        state.pending_options = []
        state.pending_kind = None
        return
    snap = sessions.snapshot(state.session_id)
    if snap.pending is None:
        state.pending_options = []
        state.pending_kind = None
    else:
        state.pending_options = list(snap.pending.options.values())
        state.pending_kind = snap.pending.kind


def expand_pending_shortcut(raw: str, state: TuiState) -> str:
    """Allow typing `1`/`2` for clarification picks or `y`/`n` for confirmations."""
    stripped = raw.strip()
    if state.pending_kind == "pick" and stripped.isdigit():
        idx = int(stripped)
        if 1 <= idx <= len(state.pending_options):
            return state.pending_options[idx - 1]
    if state.pending_kind == "confirm":
        low = stripped.lower()
        if low in ("y", "yes"):
            return "yes"
        if low in ("n", "no"):
            return "no"
    return raw


def _render_entities_list(core: Any, query: str, *, theme: Theme, width: int) -> str:
    catalog = getattr(core, "catalog", None)
    if catalog is None or not getattr(catalog, "entities", None):
        return render_notice("No catalog loaded on this Core instance.", tone="muted", theme=theme, width=width)
    needle = query.strip().lower()
    controllable = set(getattr(catalog, "controllable", ()))
    rows = []
    for eid, ce in sorted(catalog.entities.items()):
        if controllable and eid not in controllable:
            continue
        hay = f"{eid} {ce.name} {ce.area_id or ''}".lower()
        if needle and needle not in hay:
            continue
        rows.append((eid, ce.name, ce.area_id or "global"))
    if not rows:
        return render_notice(f"No controllable entities matching '{query}'.", tone="muted", theme=theme, width=width)
    bar = theme.hairline("│ ")
    shown = rows[:24]
    lines = [
        f"{bar}{theme.paint(f'{eid:<34}', HEX_CYAN)} {theme.text(f'{name:<22}')} {theme.muted(area_id)}"
        for eid, name, area_id in shown
    ]
    if len(rows) > len(shown):
        lines.append(f"{bar}{theme.muted(f'Showing {len(shown)} of {len(rows)} entities. Filter with /entities <term>.')}")
    return "\n".join(lines)


def _handle_memory_command(core: Any, arg: str, state: TuiState, *, theme: Theme, width: int) -> str:
    store = getattr(core, "memory", None)
    if store is None:
        return render_notice("Memory store unavailable on this Core instance.", tone="muted", theme=theme, width=width)
    parts = arg.split(maxsplit=1)
    if parts and parts[0] == "forget":
        fact_id = parts[1].strip() if len(parts) > 1 else ""
        if not fact_id:
            return render_notice("Usage: /memory forget <fact_id>", tone="warn", theme=theme, width=width)
        removed = store.remove(fact_id)
        if removed is None:
            return render_notice(f"No fact with id '{fact_id}'.", tone="warn", theme=theme, width=width)
        return render_notice(f"Forgot {fact_id}: {removed.text}", tone="ok", theme=theme, width=width)
    facts = store.visible(state.person) if state.person else store.all()
    if not facts:
        return render_notice("No remembered facts.", tone="muted", theme=theme, width=width)
    bar = theme.hairline("│ ")
    lines = [
        f"{bar}{theme.muted(f.id)}  {theme.paint(f'{f.owner:<10}', HEX_INDIGO)}  {theme.text(f.text)}"
        for f in facts
    ]
    return "\n".join(lines)


def handle_slash_command(command: str, core: Any, state: TuiState, *, theme: Theme, width: int) -> tuple[str | None, str | None]:
    """Process a slash command. Returns `(output_text, action)` where action is None, 'quit', or 'clear'."""
    parts = command.strip().split(maxsplit=1)
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd in ("/quit", "/exit", "/q"):
        return None, "quit"
    if cmd == "/clear":
        return None, "clear"
    if cmd == "/help":
        return render_help(theme=theme, width=width), None

    if cmd == "/area":
        if not arg:
            areas = _available_areas(core)
            opts = [("any", "No fixed area", state.area is None)] + [
                (aid, name, state.area == aid) for aid, name in areas
            ]
            return render_options_list(
                opts,
                empty_hint="No areas loaded from Home Assistant." if not areas else None,
                usage_hint="Switch with /area <id>",
                theme=theme,
            ), None
        if arg.lower() in ("any", "none", "clear"):
            state.area = None
            return render_notice("Speaker area cleared (any).", tone="ok", theme=theme, width=width), None
        areas = dict(_available_areas(core))
        if areas:
            low = arg.lower()
            match = next((aid for aid, name in areas.items() if aid.lower() == low or name.lower() == low), None)
            if match is None:
                return render_notice(f"Unknown area '{arg}'. Try one of: {', '.join(sorted(areas))}",
                                     tone="warn", theme=theme, width=width), None
            state.area = match
        else:
            state.area = arg
        return render_notice(f"Speaker area set to {state.area}.", tone="ok", theme=theme, width=width), None

    if cmd == "/person":
        if not arg:
            people = _available_people(core)
            opts = [("none", "Anonymous speaker", state.person is None)] + [
                (pid, name, state.person == pid) for pid, name in people
            ]
            return render_options_list(
                opts,
                empty_hint="No profiles in people.toml (~/.config/house-intent/config/people.toml)." if not people else None,
                usage_hint="Switch with /person <id>" if people else None,
                theme=theme,
            ), None
        if arg.lower() in ("none", "anonymous", "clear"):
            state.person = None
            return render_notice("Speaker set to anonymous.", tone="ok", theme=theme, width=width), None
        people = dict(_available_people(core))
        if people:
            low = arg.lower()
            match = next((pid for pid, name in people.items() if pid.lower() == low or name.lower() == low), None)
            if match is None:
                return render_notice(f"Unknown person '{arg}'. Available: {', '.join(sorted(people))}",
                                     tone="warn", theme=theme, width=width), None
            state.person = match
        else:
            state.person = arg
        return render_notice(f"Speaker set to {state.person}.", tone="ok", theme=theme, width=width), None

    if cmd in ("/trace", "/inspect"):
        low = arg.lower()
        if low == "on":
            state.trace_mode = True
            return render_notice("Inline trace enabled.", tone="ok", theme=theme, width=width), None
        if low == "off":
            state.trace_mode = False
            return render_notice("Inline trace disabled.", tone="muted", theme=theme, width=width), None
        if low == "last" or cmd == "/inspect":
            if state.last_result is None:
                return render_notice("No turn recorded yet.", tone="muted", theme=theme, width=width), None
            return render_trace(state.last_result, theme=theme, width=width,
                                policy_act=_policy_act_threshold(core)), None
        state.trace_mode = not state.trace_mode
        label = "enabled" if state.trace_mode else "disabled"
        out = render_notice(f"Inline trace {label}.", tone="ok" if state.trace_mode else "muted",
                            theme=theme, width=width)
        if state.trace_mode and state.last_result is not None:
            trace = render_trace(state.last_result, theme=theme, width=width,
                                 policy_act=_policy_act_threshold(core))
            if trace:
                out = f"{out}\n{trace}"
        return out, None

    if cmd == "/json":
        if state.last_result is None:
            return render_notice("No turn recorded yet.", tone="muted", theme=theme, width=width), None
        return render_json(state.last_result, theme=theme, width=width), None

    if cmd == "/entities":
        return _render_entities_list(core, arg, theme=theme, width=width), None

    if cmd == "/memory":
        return _handle_memory_command(core, arg, state, theme=theme, width=width), None

    if cmd == "/cancel":
        sessions = getattr(core, "sessions", None)
        if sessions is not None:
            sessions.clear_pending(state.session_id)
        state.pending_options = []
        state.pending_kind = None
        return render_notice("Pending clarification cleared.", tone="muted", theme=theme, width=width), None

    return render_notice(f"Unknown command '{cmd}'. Type /help for controls.", tone="warn", theme=theme, width=width), None


# ---------------------------------------------------------------------------
# Interactive prompt_toolkit session
# ---------------------------------------------------------------------------

_SLASH_COMMANDS: tuple[tuple[str, str], ...] = (
    ("/area", "Switch speaker area"),
    ("/person", "Switch speaker profile"),
    ("/trace", "Toggle Jev probabilities and safety trace"),
    ("/json", "Inspect Result JSON for last turn"),
    ("/entities", "List controllable entities"),
    ("/memory", "List or forget remembered facts"),
    ("/cancel", "Clear pending clarification"),
    ("/clear", "Clear screen"),
    ("/help", "Show commands and shortcuts"),
    ("/quit", "Exit session"),
)


def _history_store():
    from prompt_toolkit.history import FileHistory, InMemoryHistory

    base = Path(os.path.expanduser(os.environ.get("HOUSE_INTENT_DATA_DIR") or "~/.local/share/house-intent"))
    try:
        base.mkdir(parents=True, exist_ok=True)
        return FileHistory(str(base / "tui_history"))
    except OSError:
        return InMemoryHistory()


def _build_completer(core: Any):
    from prompt_toolkit.completion import Completer, Completion

    class SlashCompleter(Completer):
        def get_completions(self, document, complete_event) -> Iterable[Completion]:
            text = document.text_before_cursor.lstrip()
            if not text.startswith("/"):
                return
            if " " not in text:
                low = text.lower()
                for cmd, desc in _SLASH_COMMANDS:
                    if cmd.startswith(low):
                        yield Completion(cmd, start_position=-len(text), display=cmd, display_meta=desc)
                return

            cmd, _, rest = text.partition(" ")
            cmd = cmd.lower()
            rest = rest.lstrip()
            prefix = rest.lower()
            if cmd == "/area":
                candidates = [("any", "No fixed area"), *_available_areas(core)]
                for aid, name in candidates:
                    if aid.lower().startswith(prefix) or name.lower().startswith(prefix):
                        yield Completion(aid, start_position=-len(rest), display=aid, display_meta=name)
            elif cmd == "/person":
                people = _available_people(core)
                none_desc = "Anonymous speaker" if people else "Anonymous (no people.toml profiles)"
                candidates = [("none", none_desc), *people]
                for pid, name in candidates:
                    if pid.lower().startswith(prefix) or name.lower().startswith(prefix):
                        yield Completion(pid, start_position=-len(rest), display=pid, display_meta=name)
            elif cmd == "/trace":
                for opt, desc in (("on", "Always show trace"), ("off", "Hide trace"), ("last", "Show last turn trace")):
                    if opt.startswith(prefix):
                        yield Completion(opt, start_position=-len(rest), display=opt, display_meta=desc)
            elif cmd == "/memory":
                if "forget".startswith(prefix):
                    yield Completion("forget", start_position=-len(rest), display="forget", display_meta="Delete a fact by id")

    return SlashCompleter()


def _build_pt_style():
    from prompt_toolkit.styles import Style

    return Style.from_dict({
        "prompt": f"bold {HEX_CYAN}",
        "prompt.clarify": f"bold {HEX_AMBER}",
        "placeholder": HEX_DIM,
        "bottom-toolbar": f"noreverse bg:default {HEX_MUTED}",
        "bottom-toolbar.text": f"noreverse bg:default {HEX_MUTED}",
        "tb.brand": f"noreverse bg:default bold {HEX_TEXT}",
        "tb.key": f"noreverse bg:default {HEX_MUTED}",
        "tb.val": f"noreverse bg:default {HEX_SECONDARY}",
        "tb.ok": f"noreverse bg:default {HEX_EMERALD}",
        "tb.warn": f"noreverse bg:default {HEX_AMBER}",
        "tb.cyan": f"noreverse bg:default {HEX_CYAN}",
        "tb.dim": f"noreverse bg:default {HEX_DIM}",
        "completion-menu": f"bg:{HEX_SURFACE} {HEX_SECONDARY}",
        "completion-menu.completion": f"bg:{HEX_SURFACE} {HEX_SECONDARY}",
        "completion-menu.completion.current": f"bg:{HEX_SURFACE_ACTIVE} {HEX_CYAN} bold",
        "completion-menu.meta.completion": f"bg:{HEX_SURFACE} {HEX_MUTED}",
        "completion-menu.meta.completion.current": f"bg:{HEX_SURFACE_ACTIVE} {HEX_SECONDARY}",
        "scrollbar.background": f"bg:{HEX_SURFACE}",
        "scrollbar.button": f"bg:{HEX_HAIRLINE}",
    })


def _animations_enabled(theme: Theme) -> bool:
    return theme.color and os.environ.get("HOUSE_INTENT_NO_ANIM") != "1"


def _accepts_kwarg(fn: Any, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


def text_sink(view: "_LiveStreamView"):
    """Core streams Luna/Hermes text through the same async sink the voice bridge uses."""
    async def on_text(delta: str) -> None:
        view.on_token(delta)
    return on_text


class _LiveStreamView:
    """Renders streaming LLM tokens live in-place behind an indigo gutter."""

    def __init__(self, *, theme: Theme, width: int, stream: Any) -> None:
        self.theme = theme
        self.width = width
        self.stream = stream
        self.text = ""
        self.printed_lines = 0
        self.had_tokens = False
        self.spinner_drawn = False

    def _clear_spinner(self) -> None:
        if self.spinner_drawn:
            self.stream.write(f"{SYNC_START}\r\x1b[2K{SYNC_END}")
            self.spinner_drawn = False

    def _erase_streamed(self) -> None:
        if self.printed_lines > 0:
            self.stream.write(f"{SYNC_START}\x1b[{self.printed_lines}A\r\x1b[J{SYNC_END}")
            self.stream.flush()
            self.printed_lines = 0

    def on_token(self, delta: str) -> None:
        if not delta:
            return
        if not self.had_tokens:
            self._clear_spinner()
            self.had_tokens = True
            _set_title("House Intent · answering", self.stream, enabled=self.theme.color)
        self.text += delta
        self._redraw(show_cursor=True)

    def on_reset(self) -> None:
        self._erase_streamed()
        self.text = ""

    def _redraw(self, *, show_cursor: bool) -> None:
        rows = shutil.get_terminal_size(fallback=(88, 24)).lines
        if self.printed_lines >= max(4, rows - 2):
            return
        gutter = self.theme.paint("┃ ", HEX_INDIGO)
        lines = _wrap_gutter(self.text, gutter=gutter, width=self.width, style_fn=self.theme.text)
        if show_cursor and lines:
            lines[-1] = lines[-1] + self.theme.paint("▍", HEX_INDIGO)
        buf = [SYNC_START]
        if self.printed_lines > 0:
            buf.append(f"\x1b[{self.printed_lines}A\r")
        for ln in lines:
            buf.append(f"\x1b[2K{ln}\n")
        extra = self.printed_lines - len(lines)
        if extra > 0:
            buf.append("\x1b[J")
        buf.append(SYNC_END)
        self.stream.write("".join(buf))
        self.stream.flush()
        self.printed_lines = len(lines)

    def finish(self) -> None:
        self._clear_spinner()
        self._erase_streamed()


async def _spin_while(coro, *, label: str, theme: Theme, stream: Any,
                      live: _LiveStreamView | None = None) -> Any:
    """Render a quiet single-line transient spinner with DEC 2026 sync, yielding immediately on live tokens."""
    task = asyncio.ensure_future(coro)
    idx = 0
    drew = False
    try:
        while not task.done():
            if live is None or not live.had_tokens:
                frame = _SPINNER_FRAMES[idx % len(_SPINNER_FRAMES)]
                idx += 1
                glyph = theme.paint(frame, HEX_CYAN)
                text = theme.muted(label)
                stream.write(f"{SYNC_START}\r\x1b[2K{glyph} {text}{SYNC_END}")
                stream.flush()
                drew = True
                if live is not None:
                    live.spinner_drawn = True
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=0.08)
            except asyncio.TimeoutError:
                continue
        return await task
    finally:
        if drew and (live is None or live.spinner_drawn):
            stream.write(f"{SYNC_START}\r\x1b[2K{SYNC_END}")
            stream.flush()
            if live is not None:
                live.spinner_drawn = False


async def _write_turn_output(result: Result, *, theme: Theme, width: int, show_trace: bool,
                             policy_act: float | None, stream: Any) -> None:
    """Write turn reply immediately, then smoothly ease-in trace probability bars when enabled."""
    body_lines = _render_turn_body(result, theme=theme, width=width)
    choices, _ = _extract_top_signals(result)
    animate = show_trace and bool(choices) and _animations_enabled(theme)
    if not animate:
        rendered = render_turn(result, theme=theme, width=width, show_trace=show_trace, policy_act=policy_act)
        stream.write(rendered + "\n\n")
        stream.flush()
        return

    if body_lines:
        stream.write("\n".join(body_lines) + "\n")
        stream.flush()

    footer = _telemetry_footer(result, theme)
    frames = 10
    prev_count = 0
    for step in range(1, frames + 1):
        progress = step / frames
        trace_block = render_trace(result, theme=theme, width=width, policy_act=policy_act, progress=progress)
        tail_lines = (trace_block.splitlines() if trace_block else []) + [footer]
        buf = [SYNC_START]
        if prev_count > 0:
            buf.append(f"\x1b[{prev_count}A\r")
        for ln in tail_lines:
            buf.append(f"\x1b[2K{ln}\n")
        buf.append(SYNC_END)
        stream.write("".join(buf))
        stream.flush()
        prev_count = len(tail_lines)
        if step < frames:
            await asyncio.sleep(0.02)

    stream.write("\n")
    stream.flush()


def _set_title(title: str, stream: Any, *, enabled: bool) -> None:
    if enabled:
        stream.write(f"\x1b]0;{title}\x07")
        stream.flush()


async def _run_interactive(core: CommandCore, state: TuiState) -> None:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.formatted_text import FormattedText
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.shortcuts import CompleteStyle

    stream = sys.stdout
    theme = Theme(color=_supports_color(stream))

    stream.write("\n")
    stream.flush()
    _set_title("House Intent", stream, enabled=theme.color)

    kb = KeyBindings()

    @kb.add("c-t")
    def _toggle_trace(event) -> None:
        state.trace_mode = not state.trace_mode
        event.app.invalidate()

    @kb.add("c-l")
    def _clear_screen(event) -> None:
        event.app.renderer.clear()
        stream.write("\x1b[2J\x1b[H\n")
        stream.flush()

    def _prompt_tokens() -> FormattedText:
        if state.pending_kind is not None:
            return FormattedText([("class:prompt.clarify", "? ")])
        return FormattedText([("class:prompt", "› ")])

    def _placeholder() -> FormattedText:
        if state.pending_kind == "pick" and state.pending_options:
            return FormattedText([("class:placeholder", f"Pick 1-{len(state.pending_options)}, reply naturally, or /cancel")])
        if state.pending_kind == "confirm":
            return FormattedText([("class:placeholder", "Confirm with y/n, reply naturally, or /cancel")])
        return FormattedText([("class:placeholder", "Type a command or / for controls")])

    def _toolbar() -> FormattedText:
        w = _terminal_width()
        left: list[tuple[str, str]] = [
            ("class:tb.dim", "  "),
            ("class:tb.brand", "House Intent"),
            ("class:tb.key", "  area "),
            ("class:tb.val", state.area or "any"),
            ("class:tb.key", "  person "),
            ("class:tb.val", state.person or "none"),
            ("class:tb.key", "  trace "),
            ("class:tb.cyan" if state.trace_mode else "class:tb.dim", "on" if state.trace_mode else "off"),
        ]
        if state.pending_kind is not None:
            left.extend([("class:tb.dim", "  "), ("class:tb.warn", "awaiting reply")])
        right_str = "Ctrl+T trace  / commands"
        left_len = sum(len(t) for _, t in left)
        gap = w - left_len - len(right_str) - 2
        if gap >= 2:
            left.append(("class:tb.dim", " " * gap + right_str))
        return FormattedText(left)

    from prompt_toolkit.output import ColorDepth

    colorterm = os.environ.get("COLORTERM", "").lower()
    depth = (
        ColorDepth.MONOCHROME if not theme.color else (
            ColorDepth.TRUE_COLOR if colorterm in ("truecolor", "24bit") else None
        )
    )

    session: PromptSession[str] = PromptSession(
        history=_history_store(),
        completer=_build_completer(core),
        complete_while_typing=True,
        complete_style=CompleteStyle.COLUMN,
        reserve_space_for_menu=8,
        style=_build_pt_style(),
        color_depth=depth,
        key_bindings=kb,
    )

    try:
        while True:
            _sync_pending_from_core(core, state)
            try:
                raw = await session.prompt_async(
                    _prompt_tokens,
                    placeholder=_placeholder,
                    bottom_toolbar=_toolbar,
                )
            except KeyboardInterrupt:
                if state.pending_kind is not None:
                    sessions = getattr(core, "sessions", None)
                    if sessions is not None:
                        sessions.clear_pending(state.session_id)
                    state.pending_options = []
                    state.pending_kind = None
                    stream.write(render_notice("Pending clarification cancelled.", tone="muted",
                                               theme=theme, width=_terminal_width()) + "\n\n")
                    stream.flush()
                    continue
                stream.write("\n")
                stream.flush()
                return
            except EOFError:
                stream.write("\n")
                stream.flush()
                return

            command = raw.strip()
            if not command:
                continue

            width = _terminal_width()
            if command.startswith("/"):
                output, action = handle_slash_command(command, core, state, theme=theme, width=width)
                if action == "quit":
                    return
                if action == "clear":
                    stream.write("\x1b[2J\x1b[H\n")
                    stream.flush()
                    continue
                if output:
                    stream.write(output + "\n\n")
                    stream.flush()
                continue

            utterance = expand_pending_shortcut(command, state)
            _set_title("House Intent · routing", stream, enabled=theme.color)
            live = _LiveStreamView(theme=theme, width=width, stream=stream)
            handle_kwargs: dict[str, Any] = {
                "speaker_area": state.area,
                "session_id": state.session_id,
                "person": state.person,
            }
            if _accepts_kwarg(core.handle, "on_text"):
                handle_kwargs["on_text"] = text_sink(live)
            try:
                result = await _spin_while(
                    core.handle(utterance, **handle_kwargs),
                    label="routing…",
                    theme=theme,
                    stream=stream,
                    live=live,
                )
            except Exception as exc:  # Keep the session usable after a command error.
                live.finish()
                _set_title("House Intent", stream, enabled=theme.color)
                stream.write(render_notice(f"{type(exc).__name__}: {exc}", tone="error",
                                           theme=theme, width=width) + "\n\n")
                stream.flush()
                continue

            live.finish()
            state.last_result = result
            state.turn_count += 1
            _sync_pending_from_core(core, state)
            _set_title("House Intent · awaiting reply" if state.pending_kind is not None else "House Intent",
                       stream, enabled=theme.color)

            await _write_turn_output(
                result,
                theme=theme,
                width=width,
                show_trace=state.trace_mode,
                policy_act=_policy_act_threshold(core),
                stream=stream,
            )
    finally:
        _set_title("", stream, enabled=theme.color)


# ---------------------------------------------------------------------------
# Plain fallback & public entrypoint
# ---------------------------------------------------------------------------

async def _run_plain(core: CommandCore, state: TuiState, *, reader: Callable[[str], str],
                     writer: Callable[[str], None]) -> None:
    writer(f"House Intent • {state.ha_name} • area: {state.area or 'any'} • person: {state.person or 'unknown'} • answers: {state.fallback_name}")
    writer("Type a home command. /help for controls; /quit to exit.")
    while True:
        _sync_pending_from_core(core, state)
        try:
            command = (await asyncio.to_thread(reader, "home> ")).strip()
        except (EOFError, KeyboardInterrupt):
            writer("")
            return
        if not command:
            continue
        if command in ("/quit", "/exit"):
            return
        if command == "/help":
            writer("Enter a natural-language command or a reply to a clarification. /quit exits.")
            continue
        if command.startswith("/"):
            out, action = handle_slash_command(command, core, state, theme=Theme(color=False), width=80)
            if action == "quit":
                return
            if out:
                for line in out.splitlines():
                    writer(line)
            continue
        utterance = expand_pending_shortcut(command, state)
        try:
            result = await core.handle(utterance, speaker_area=state.area, session_id=state.session_id, person=state.person)
        except Exception as exc:  # Keep the session usable after a command error.
            writer(f"[error] {type(exc).__name__}: {exc}")
            continue
        state.last_result = result
        state.turn_count += 1
        for line in format_result(result):
            writer(line)


async def run(core: CommandCore, *, ha_name: str, area: str | None = None, person: str | None = None,
              fallback_name: str = "luna", reader: Callable[[str], str] | None = None,
              writer: Callable[[str], None] | None = None) -> None:
    """Keep one Core and session alive while the user enters commands."""
    state = TuiState(ha_name=ha_name, area=area, person=person, fallback_name=fallback_name)
    interactive = reader is None and writer is None and sys.stdin.isatty() and sys.stdout.isatty()
    if interactive:
        await _run_interactive(core, state)
        return
    await _run_plain(core, state, reader=reader or input, writer=writer or print)
