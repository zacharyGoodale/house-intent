"""Interactive terminal commands use the normal Core path and keep session context."""

import os

from house_intent import cli
from house_intent.config import load_settings
from house_intent.core import Core
from house_intent.ha.stub import StubHA
from house_intent.luna import NullLuna
from house_intent.tui import (
    Theme,
    TuiState,
    _build_completer,
    _LiveStreamView,
    _write_turn_output,
    expand_pending_shortcut,
    handle_slash_command,
    render_json,
    render_trace,
    render_turn,
    run,
    strip_ansi,
)
from tests.fakes import FakeJev
from tests.unit.test_core import make_core


async def test_tui_executes_follow_up_in_one_session():
    jev = FakeJev({"intent": "device_control", "scope": "one_named", "target": "light.alder",
                   "light_action": "turn_off"})
    ha = StubHA.default()
    core = await Core.create(load_settings(), ha, jev, NullLuna(), clock=lambda: ha.now)
    commands = iter(["turn off Alder", "/help", "/quit"])
    lines = []
    await run(core, ha_name="stub", area="living_room", reader=lambda _: next(commands), writer=lines.append)
    assert [call.describe() for call in ha.calls] == ["light.turn_off light.alder {}"]
    assert any("[executed] Turning off Alder." in line for line in lines)
    assert any("light.turn_off light.alder" in line for line in lines)
    assert len(jev.calls) == 1
    assert core.sessions.snapshot("terminal").recent_targets == ["light.alder"]


def test_tui_defaults_to_real_and_requires_live_opt_in(monkeypatch, capsys):
    monkeypatch.delenv("HOUSE_INTENT_ALLOW_REAL", raising=False)
    assert cli.build_parser().parse_args(["tui"]).ha == "real"
    assert cli.main(["tui", "--no-llm"]) == 2
    assert "HOUSE_INTENT_ALLOW_REAL=1" in capsys.readouterr().err


async def test_tui_shows_clarification_options():
    ha = StubHA.default()
    core = await Core.create(load_settings(), ha, FakeJev({"intent": "device_control", "scope": "unspecified",
                                                            "device_type": "light", "light_action": "turn_on"}),
                             NullLuna(), clock=lambda: ha.now)
    commands = iter(["lights on", "/quit"])
    lines = []
    await run(core, ha_name="stub", reader=lambda _: next(commands), writer=lines.append)
    assert any("[clarify]" in line for line in lines)
    assert not ha.calls


async def test_styled_renderer_covers_executed_refused_and_trace():
    settings = load_settings(demo=True)
    ha = StubHA.default()
    jev = FakeJev({"intent": "device_control", "scope": "one_named", "target": "light.alder",
                   "light_action": "turn_off"})
    core = await Core.create(settings, ha, jev, NullLuna(), clock=lambda: ha.now)

    res_ok = await core.handle("turn off Alder", speaker_area="living_room", session_id="t1")
    colored = render_turn(res_ok, theme=Theme(color=True), width=84, show_trace=True, policy_act=settings.policy.act)
    plain = strip_ansi(colored)
    assert "\x1b[38;2;" in colored
    assert "┃ " in plain
    assert "light.turn_off" in plain
    assert "light.alder" in plain
    assert "pre_gate pass" in plain
    assert "guard 1 call(s) ok" in plain

    res_blocked = await core.handle("unlock the front door", speaker_area="living_room", session_id="t1")
    blocked_plain = strip_ansi(render_turn(res_blocked, theme=Theme(color=False), width=84, show_trace=True))
    assert "pre_gate/lock" in blocked_plain
    assert "pre_gate blocked (layer 1)" in blocked_plain

    js = strip_ansi(render_json(res_ok, theme=Theme(color=False), width=84))
    assert '"outcome": "executed"' in js


async def test_slash_commands_and_clarification_shortcuts():
    settings = load_settings(demo=True)
    ha = StubHA.default()
    jev = FakeJev({"intent": "device_control", "scope": "unspecified", "device_type": "light", "light_action": "turn_on"})
    core = await Core.create(settings, ha, jev, NullLuna(), clock=lambda: ha.now)
    state = TuiState()
    assert state.trace_mode is True
    theme = Theme(color=False)

    # /area with no args lists available areas
    out, action = handle_slash_command("/area", core, state, theme=theme, width=80)
    assert action is None
    assert "any" in (out or "")
    assert "living_room" in (out or "")

    # /person with no args lists available profiles
    out, action = handle_slash_command("/person", core, state, theme=theme, width=80)
    assert action is None
    assert "none" in (out or "")
    for pid in settings.people:
        assert pid in (out or "")

    out, action = handle_slash_command("/area living_room", core, state, theme=theme, width=80)
    assert action is None
    assert state.area == "living_room"
    assert "living_room" in (out or "")

    out, _ = handle_slash_command("/trace off", core, state, theme=theme, width=80)
    assert state.trace_mode is False
    assert "disabled" in (out or "")

    out, _ = handle_slash_command("/entities alder", core, state, theme=theme, width=80)
    assert "light.alder" in (out or "")

    _, action = handle_slash_command("/quit", core, state, theme=theme, width=80)
    assert action == "quit"

    # Pending shortcut expansion
    state.pending_kind = "pick"
    state.pending_options = ["Alder", "Floor lamp"]
    assert expand_pending_shortcut("1", state) == "Alder"
    assert expand_pending_shortcut("2", state) == "Floor lamp"
    assert expand_pending_shortcut("9", state) == "9"

    state.pending_kind = "confirm"
    assert expand_pending_shortcut("y", state) == "yes"
    assert expand_pending_shortcut("n", state) == "no"


async def test_slash_completer_only_triggers_on_slash():
    from prompt_toolkit.completion import CompleteEvent
    from prompt_toolkit.document import Document

    settings = load_settings(demo=True)
    ha = StubHA.default()
    core = await Core.create(settings, ha, FakeJev({}), NullLuna(), clock=lambda: ha.now)
    completer = _build_completer(core)
    ev = CompleteEvent()

    assert list(completer.get_completions(Document("turn on the lights"), ev)) == []
    root_cmds = [c.text for c in completer.get_completions(Document("/"), ev)]
    assert "/area" in root_cmds
    assert "/trace" in root_cmds
    assert "/quit" in root_cmds

    area_opts = [c.text for c in completer.get_completions(Document("/area "), ev)]
    assert "any" in area_opts
    assert "living_room" in area_opts

    person_opts = [c.text for c in completer.get_completions(Document("/person "), ev)]
    assert "none" in person_opts
    for pid in settings.people:
        assert pid in person_opts


def test_tui_live_flag_parses():
    parser = cli.build_parser()
    assert parser.parse_args(["tui", "--live"]).live is True
    assert not hasattr(parser.parse_args(["tui"]), "demo")


def test_load_service_env_resolves_user_token(tmp_path, monkeypatch):
    import json

    for key in ("HA_URL", "HA_TOKEN", "TYPESAFE_API_KEY", "HOUSE_INTENT_FALLBACK"):
        monkeypatch.delenv(key, raising=False)
    (tmp_path / "service.env").write_text(
        "HA_URL=http://127.0.0.1:8123\n"
        "HA_TOKEN_SAMPLE=tok_secret\n"
        "TYPESAFE_API_KEY=ts_key\n"
        "HOUSE_INTENT_FALLBACK=luna\n",
        encoding="utf-8",
    )
    (tmp_path / "users.json").write_text(
        json.dumps({"uid1": {"token_env": "HA_TOKEN_SAMPLE", "person": "alex"}}),
        encoding="utf-8",
    )
    person = cli._load_service_env(service_dir=tmp_path)
    assert person == "alex"
    assert os.environ["HA_URL"] == "http://127.0.0.1:8123"
    assert os.environ["HA_TOKEN"] == "tok_secret"
    assert os.environ["TYPESAFE_API_KEY"] == "ts_key"
    assert os.environ["HOUSE_INTENT_FALLBACK"] == "luna"


async def test_trace_animation_frames_and_live_stream_view():
    import io

    settings = load_settings(demo=True)
    ha = StubHA.default()
    jev = FakeJev({"intent": "device_control", "scope": "one_named", "target": "light.alder",
                   "light_action": "turn_off"})
    core = await Core.create(settings, ha, jev, NullLuna(), clock=lambda: ha.now)
    res = await core.handle("turn off Alder", speaker_area="living_room", session_id="anim1")

    t0 = strip_ansi(render_trace(res, theme=Theme(color=False), width=84, policy_act=settings.policy.act, progress=0.0))
    t1 = strip_ansi(render_trace(res, theme=Theme(color=False), width=84, policy_act=settings.policy.act, progress=1.0))
    assert "0.00" in t0 and t0 != t1  # bars draw in from zero to the recorded probabilities

    buf = io.StringIO()
    await _write_turn_output(res, theme=Theme(color=True), width=84, show_trace=True,
                             policy_act=settings.policy.act, stream=buf)
    out = buf.getvalue()
    assert "\x1b[?2026h" in out
    assert "Turning off Alder." in strip_ansi(out)

    sbuf = io.StringIO()
    live = _LiveStreamView(theme=Theme(color=True), width=80, stream=sbuf)
    live.on_token("It is ")
    live.on_token("sunny today.")
    assert live.had_tokens is True
    assert live.printed_lines == 1
    assert "It is sunny today." in strip_ansi(sbuf.getvalue())
    live.on_reset()
    assert live.text == ""
    assert live.printed_lines == 0
    live.finish()


async def test_core_streams_answers_into_the_live_view():
    """The TUI uses Core's on_text stream (shared with the voice bridge), not a separate path."""
    import io
    from house_intent.luna import LunaReply
    from house_intent.tui import Theme, _LiveStreamView, text_sink

    class StreamingLuna:
        async def answer(self, text, *, on_text=None, **kwargs):
            for part in ("Clear ", "skies."):
                await on_text(part)
            return LunaReply("Clear skies.", "r1", 1, 1, 1.0, "test")

    core, _ = await make_core(FakeJev({"intent": "general"}), StreamingLuna())
    view = _LiveStreamView(theme=Theme(color=False), width=60, stream=io.StringIO())
    result = await core.handle("will it be clear?", session_id="t", on_text=text_sink(view))
    assert view.text == "Clear skies." == result.reply
