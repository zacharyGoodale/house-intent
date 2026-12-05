# House Intent

A voice-command router for Home Assistant. It turns a transcript into a spoken reply, a confirmation chime, or a guarded Home Assistant service call. Each turn uses one Jev (TypeSafe System One) request to classify intent and targets. The router checks the result before it acts. Optional Hermes and OpenAI backends answer open-ended questions.

## Try the demo

Clone the repository and run these commands from the checkout. You need Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

    uv sync --locked
    uv run pytest

The default test suite uses the fictional demo home in `demo/` and fake clients. Set `TYPESAFE_API_KEY` in your environment to try these CLI examples.

    uv run house-intent ask "turn on the living room lights" --area living_room --no-llm
    uv run house-intent ask "what's on my calendar today" --person riley --no-llm
    uv run house-intent tui --ha stub --area living_room --no-llm

These commands use StubHA, an in-memory Home Assistant demo. `--no-llm` disables the optional conversational backends. The CLI still calls Jev.

## Connect Home Assistant

House Intent reads your home from Home Assistant: areas are rooms, floors group them, and the entities you expose to Assist are what voice can control. It needs no config files. Add optional overrides in `~/.config/house-intent/config/` for extra names, per-room defaults, household members, safety additions, or new device kinds. See the [configuration guide](docs/configuration.md). See the [Home Assistant setup guide](docs/home-assistant.md) for real-HA access and the authenticated voice bridge. See the [usage guide](docs/usage.md) for routing, optional backends, and local data. To let AI agents such as Claude Code use your home, see [Connect AI agents over MCP](docs/home-assistant.md#connect-ai-agents-over-mcp).

## Add voice

Home Assistant's Assist pipeline turns speech into text, hands it to House Intent, and speaks the reply. This repository includes a speech service, `house-intent-speech`, that runs speech-to-text and text-to-speech on local models on an Apple Silicon Mac: on the same machine as the bridge, or on another machine on your LAN. You can also skip it and use any speech provider Home Assistant supports, such as Home Assistant Cloud, a cloud integration, or local Wyoming services. See the [voice pipeline guide](docs/speech.md).

## Evaluate

    uv run python eval/validate_golden.py
    uv run house-intent eval --no-llm --limit 20

The validator runs offline. The CLI eval calls Jev against the fictional home and writes results to the ignored `eval/runs/` directory. Live integration tests are separately marked and opt-in.

## Project layout

- `src/house_intent/` holds the router, policy, CLI, bridge, and MCP endpoint.
- `src/house_intent/speech/` is the optional speech service (STT and TTS). Install it with the `speech-mac` extra.
- `custom_components/house_intent/` provides Home Assistant conversation, STT, TTS, and schedules.
- `demo/` is the fictional demo home: its registry snapshot, states and `config/`, used by StubHA, tests and eval.
- `tests/` and `eval/` exercise routing, safety, and integration behavior.
