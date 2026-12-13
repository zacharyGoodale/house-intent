# Hermes voice trial

The default `[hermes]` setting is `voice_mode = "text"`. To try audio, set
`voice_mode = "astra"` in that section of the bridge's private house_intent.toml.
Use the Hermes fallback and the matching House Intent STT and conversation entities.

## Hands-free follow-ups

With House Intent STT and a satellite that supports Assist conversation continuation,
the microphone reopens after a successful Hermes reply finishes playing. Anyone nearby
can continue the same conversation without a wake word. Allow eight seconds to start
speaking. If the microphone hears no speech, the adapter skips transcription. Background
speech can keep the turn open. Once speech starts, the usual end-of-utterance detector
and Assist recording limit apply. The eight seconds count toward that limit.

The `voice_capture` log marks these turns with `hermes_followup` and records either
`speech_start_ms` or a `followup_idle` endpoint on a full silent timeout. The dashboard
and ordinary Jev answers keep their existing behavior.

## What leaves the home

Assist still streams to local STT. During the trial the authenticated HA adapter also
sends the original mono 16 kHz PCM16 through the selected endpoint to the private
bridge. The bridge sends audio onward **only for turns routed to Hermes**. This
includes follow-ups and anyone speaking to an enabled satellite. The existing
administrator and allow_hermes checks still apply. Keep both connections private
and encrypted. Tell household members about recording before enabling the trial.

Hermes sends the current WAV and transcript to GPT-6.3 Astra at low effort via the
configured OpenAI Codex provider. The same turn can include multiple model calls.
Audio conveys delivery. It grants no permissions. The transcript defines the task.
Typed, external STT and audio-free turns use the existing text route. A rejected or
failed turn must never be replayed after a possible action.

The adapter attaches the audio after history construction at the model transport.
Transcripts and ordinary tool results still follow the normal logging and storage
settings. Local speech capture, if enabled, is separate. Provider data policies apply.
The bridge accepts at most 60 seconds of audio. A 60-second turn adds up to 2.56 MB
of base64 to the authenticated JSON request. Check reverse proxy limits.

## Install and verify

This installer targets Hermes v0.21.5, upstream 749220ef. It verifies three source
digests before patching. It expects a dedicated Hermes configuration with no existing
top-level tools section. Back up the configuration and pin the container version.

```sh
docker exec -i hermes python - check < deploy/hermes/voice.py
docker cp deploy/hermes/voice.py hermes:/opt/hermes/house_voice.py
docker exec hermes python house_voice.py install
docker restart hermes
```

The compact catalog applies to the Hermes instance. It retains the default deferred
set and defers browser, code, file, vision, skill management and delegation tools.
The listing budget is 600 tokens. Tool search, description and invocation remain
available. Each platform still controls which tools it allows. Skills retain their
index and load their instructions on demand. Discovery may add a model round.

Deploy the bridge, enable the desired mode, restart it, then update and restart
Home Assistant or reload the integration after a mode change. The authenticated
bridge models response advertises `hermes_voice`. Verify a harmless spoken
request with an explicit Hermes invocation. Check the Hermes agent log for
`house_voice model=gpt-6.3-astra effort=low` and the visible tool count. Verify a
typed turn separately. A tool search for a deferred tool can test discovery without
executing it.

## Rollback and upgrades

Set `voice_mode = "text"` and reload the bridge and HA integration. This keeps
compact tool discovery. To remove both changes, also run
`docker exec hermes python house_voice.py restore` and restart Hermes. The installer
keeps original files alongside patched files and refuses unexpected edits.
The gateway code lives in the container's writable layer. **Reapply after container
replacement** or bake the adapter into the pinned image. Test new Hermes builds
before changing the supported digests. Disable audio before replacing the gateway.
