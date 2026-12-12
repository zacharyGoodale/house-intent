from dataclasses import replace

from house_intent.config import load_settings
from house_intent.core import Core
from house_intent.ha.stub import StubHA
from house_intent.hermes import HermesWithLuna
from house_intent.models import Outcome
from house_intent.session import SessionStore
from tests.fakes import FakeJev, FakeLuna


class FakeHermes(FakeLuna):
    async def answer(self, *args, **kwargs):
        return replace(await super().answer(*args, **kwargs), model="hermes/test")


async def setup_core():
    tick = [0.0]
    sessions = SessionStore(clock=lambda: tick[0])
    ha = StubHA.default()
    jev = FakeJev({"intent": "general"})
    hermes = FakeHermes("Agent reply.")
    luna = FakeLuna()
    core = await Core.create(load_settings(), ha, jev, HermesWithLuna(hermes, luna),
                             clock=lambda: ha.now, sessions=sessions)
    return core, jev, hermes, luna, tick, ha


async def test_sticky_turns_bypass_jev_and_renew_until_exact_idle_deadline():
    core, jev, hermes, _, tick, ha = await setup_core()
    await core.handle("What's the capital of France?", session_id="s", person="riley")
    assert len(jev.calls) == 1
    tick[0] = 29
    result = await core.handle("turn off the lights", session_id="s", person="riley")
    assert result.debug.route == "hermes/conversation"
    assert result.debug.jev == []
    assert len(jev.calls) == 1
    assert hermes.calls[-1]["previous_response_id"] == "resp_1"
    assert ha.calls == []  # Hermes, rather than Core, owns the action in this route.
    tick[0] = 58
    await core.handle("and the kitchen too", session_id="s", person="riley")
    assert len(jev.calls) == 1
    tick[0] = 88  # exactly 30 seconds after the last response
    await core.handle("What's the capital of Italy?", session_id="s", person="riley")
    assert len(jev.calls) == 2
    assert hermes.calls[-1]["previous_response_id"] is None


async def test_history_follows_session_even_when_speaker_label_changes():
    core, jev, hermes, _, _, _ = await setup_core()
    await core.handle("What's the capital of France?", session_id="s", person="riley")
    await core.handle("What's the capital of Italy?", session_id="other", person="riley")
    assert hermes.calls[-1]["previous_response_id"] is None
    await core.handle("What's the capital of Spain?", session_id="s", person="morgan")
    assert len(jev.calls) == 2
    assert hermes.calls[-1]["previous_response_id"] == "resp_1"
    assert "Morgan" in hermes.calls[-1]["profile"].speaker


async def test_failover_ends_sticky_routing_and_both_down_returns_error():
    core, jev, hermes, luna, _, _ = await setup_core()
    await core.handle("What's the capital of France?", session_id="s")
    hermes.error = True
    reply = await core.handle("Why?", session_id="s")
    assert reply.debug.luna.error
    assert core.sessions.hermes_response("s") is None
    luna.error = True
    reply = await core.handle("What's the capital of Italy?", session_id="s")
    assert len(jev.calls) == 2
    assert reply.outcome == Outcome.ERROR


async def test_no_session_cannot_start_sticky_routing():
    core, jev, hermes, _, _, _ = await setup_core()
    await core.handle("What's the capital of France?")
    await core.handle("What's the capital of Italy?")
    assert len(jev.calls) == 2
    assert hermes.calls[-1]["previous_response_id"] is None


async def test_device_command_returns_to_jev_after_idle_timeout():
    core, jev, _, _, tick, ha = await setup_core()
    await core.handle("What's the capital of France?", session_id="s")
    tick[0] = 30
    jev._answers = {"intent": "device_control", "scope": "one_named", "target": "light.alder",
                    "light_action": "turn_off"}
    result = await core.handle("turn off Alder", session_id="s")
    assert result.outcome == Outcome.EXECUTED
    assert len(jev.calls) == 2
    assert result.debug.luna is None
    assert [call.describe() for call in ha.calls] == ["light.turn_off light.alder {}"]


async def test_idle_window_starts_after_slow_hermes_reply():
    core, jev, hermes, _, tick, _ = await setup_core()
    original = hermes.answer

    async def slow_reply(*args, **kwargs):
        tick[0] += 40
        return await original(*args, **kwargs)

    hermes.answer = slow_reply
    await core.handle("What's the capital of France?", session_id="s")
    tick[0] += 29
    reply = await core.handle("Why?", session_id="s")
    assert reply.debug.route == "hermes/conversation"
    assert len(jev.calls) == 1


async def test_anonymous_confirmation_continues_scene_question():
    core, jev, hermes, _, tick, _ = await setup_core()
    hermes.text = "Do you want me to replace Relax?"
    question = await core.handle("Can you save these light settings as Relax?", session_id="s", person="riley")
    assert question.outcome == Outcome.CLARIFY
    tick[0] = 22
    hermes.text = "Saved."
    reply = await core.handle("Yes.", session_id="s")
    assert reply.debug.route == "hermes/conversation"
    assert len(jev.calls) == 1
    assert hermes.calls[-1]["previous_response_id"] == "resp_1"
    assert "Riley" not in hermes.calls[-1]["profile"].speaker


async def test_agent_questions_use_the_pending_window():
    for elapsed, expected in [(59, "resp_1"), (60, None)]:
        core, _, hermes, _, tick, _ = await setup_core()
        hermes.text = "Should I save these settings?"
        await core.handle("Save this scene", session_id="s")
        tick[0] = elapsed
        await core.handle("Yes", session_id="s")
        assert hermes.calls[-1]["previous_response_id"] == expected


async def test_edit_relax_goes_to_agent_instead_of_activating_or_generic_clarification():
    for text, intent in [
        ("When we say relax, this is the level of darkness we go to.", ("activate_scene", .61)),
        ("I want you to adjust relax to this intensity of light.", ("activate_scene", .41)),
        ("Well, I would like you to make edits to what relax means.", ("device_control", .38)),
        ("Can you save these settings for the lights as relax?", "activate_scene"),
    ]:
        core, jev, hermes, _, _, ha = await setup_core()
        jev._answers = {"intent": intent, "scene": "script.common_relax"}
        reply = await core.handle(text, session_id="s")
        assert len(hermes.calls) == 1 and not ha.calls, reply.reply


async def test_brightness_without_recent_target_asks_about_lights():
    core, jev, _, _, _, ha = await setup_core()
    jev._answers = {"intent": "device_control", "device_type": "light",
                    "scope": "unspecified", "light_action": "brighten"}
    reply = await core.handle("Can you make it slightly brighter?", speaker_area="bedroom", session_id="s", person="riley")
    assert reply.outcome == Outcome.CLARIFY and "light" in reply.reply.lower()
    assert not ha.calls
    jev._answers = {"intent": "clarify_reply", "clarify_affirm": 1.0}
    confirmed = await core.handle("Yes.", session_id="s")
    assert confirmed.outcome == Outcome.EXECUTED
    assert all(call.data.get("brightness_step_pct", 0) > 0 for call in ha.calls)
