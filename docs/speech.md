# Voice pipeline and speech service

A spoken command passes through Home Assistant's Assist pipeline in four steps:

    microphone (voice satellite) → speech-to-text → House Intent → text-to-speech → speaker

House Intent is always the conversation agent in the middle. You choose where speech-to-text (STT) and text-to-speech (TTS) run. This repository includes a speech service, `house-intent-speech`, that runs both on local models, but you can use any provider Home Assistant supports instead.

## Choose where speech runs

| Option | Where it runs | Good for | What you give up |
| --- | --- | --- | --- |
| [Bundled speech service, same machine](#run-the-bundled-speech-service) | The Apple Silicon Mac that also runs the bridge | One-box setups | Needs a Mac |
| [Bundled speech service, another machine on the LAN](#serve-other-machines-on-the-lan) | A Mac on your network, such as a Mac mini, with the bridge elsewhere | Keeping speech audio local while the bridge runs on a Linux server | A second machine to look after |
| [Any Home Assistant speech provider](#use-another-speech-provider) | Home Assistant Cloud, a cloud integration such as OpenAI or Google, or Wyoming add-ons (faster-whisper and Piper) | Hardware without Apple Silicon, or no local models at all | Streamed replies and speaker identification |
| [Your own server](#bring-your-own-server) | Anything that implements the [speech API](speech-contract.md), such as a GPU box | Different models or hardware | You maintain it |

The bundled service and your own server plug into the House Intent integration and support every feature: streamed replies, where the reply starts playing while it is still being written, and speaker identification. Any other provider plugs into the Assist pipeline directly; House Intent then works as a conversation agent only.

One example setup: the bridge runs on a Linux server, and a Mac mini on the same LAN runs the bundled speech service with Parakeet and Kokoro.

## Run the bundled speech service

The bundled engines use [MLX](https://github.com/ml-explore/mlx), so they need a Mac with Apple Silicon (M1 or later). Defaults:

- STT: [Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) through `parakeet-mlx`. Whisper is an alternative.
- TTS: [Kokoro 82M](https://huggingface.co/mlx-community/Kokoro-82M-bf16) through `mlx-audio`, preset voice `af_heart`. Chatterbox is an alternative that speaks in a voice cloned from a reference recording.

On an M4 Mac mini with 16 GB, warm requests for a short command took about 0.16 s for STT and 0.17 s to synthesize a 2-second Kokoro reply. The first request downloads and loads the models, which can take a minute or more. Those are single smoke-test measurements, not benchmarks.

### 1. Install

Use native ARM64 Terminal (`uname -m` prints `arm64`). Install the Xcode command line tools, [Homebrew](https://brew.sh) and [uv](https://docs.astral.sh/uv/), then:

    brew install ffmpeg caddy
    git clone https://github.com/zacharyGoodale/house-intent.git
    cd house-intent
    uv sync --locked --extra speech-mac

Add `--extra speech-speakers` for [speaker identification](speech-speakers.md). Run `uv run pytest tests/unit/speech` to check the HTTP API with fake engines; it downloads no models.

### 2. Configure

    mkdir -p ~/.config/house-intent
    cp deploy/speech/speech.env.example ~/.config/house-intent/speech.env
    chmod 600 ~/.config/house-intent/speech.env

Generate one key per client with `openssl rand -hex 32` and put them in `SPEECH_API_KEYS`, comma-separated. Usually Home Assistant is the only client. Other settings, all optional:

| Variable | Default | Meaning |
| --- | --- | --- |
| `SPEECH_STT_BACKEND` | `parakeet` | `parakeet` or `whisper` |
| `SPEECH_STT_MODEL` | `mlx-community/parakeet-tdt-0.6b-v3` | Hugging Face ID or local path. For Whisper, try `mlx-community/whisper-large-v3-turbo`. |
| `SPEECH_TTS_BACKEND` | `kokoro` | `kokoro`, `chatterbox` or `elevenlabs` (cloud voice, see below) |
| `SPEECH_TTS_MODEL` | `mlx-community/Kokoro-82M-bf16` | For Chatterbox, `mlx-community/chatterbox-multilingual-v3` |
| `SPEECH_TTS_VOICE` | `af_heart` | Kokoro preset, such as `af_bella`, `am_adam` or `bf_emma` |
| `SPEECH_REFERENCE_AUDIO` | none | Chatterbox only: absolute path to a short, clean WAV of a voice you are allowed to use |
| `SPEECH_STREAMING_ENABLED` | `false` | Streamed replies (Kokoro or ElevenLabs) |
| `SPEECH_SPEAKER_PROFILES` | none | Enables [speaker identification](speech-speakers.md) |
| `SPEECH_CAPTURE_AUDIO` | `false` | Saves accepted commands for later speaker enrollment |

Parakeet is a good default for short English commands. Try Whisper if you speak another language, or if your own recordings show it recognizes your household better. Compare the two on 20 to 50 real commands from your own microphones.

### ElevenLabs voice with local fallback

Set `SPEECH_TTS_BACKEND=elevenlabs` to speak replies with an [ElevenLabs](https://elevenlabs.io) voice while speech-to-text and speaker ID stay local. The service asks ElevenLabs for raw 24 kHz PCM, the same format Kokoro produces, so Home Assistant needs no changes and streamed replies keep working.

| Variable | Default | Meaning |
| --- | --- | --- |
| `SPEECH_ELEVENLABS_API_KEY` | none | Required. Keep `speech.env` readable only by you (`chmod 600`). |
| `SPEECH_ELEVENLABS_VOICE_ID` | none | Required. The voice ID from the ElevenLabs voice library. |
| `SPEECH_ELEVENLABS_MODEL` | `eleven_flash_v2_5` | Flash is the low-latency model; any ElevenLabs model ID works. |
| `SPEECH_ELEVENLABS_TIMEOUT` | `3.0` | Seconds to wait to connect, and for each piece of audio. |

If ElevenLabs fails before any audio plays (no internet, a bad key, an exhausted quota or a slow response), that reply is spoken by the local Kokoro model using `SPEECH_TTS_VOICE` instead, and the service logs a warning. A reply that fails after audio has started is stopped rather than finished in a different voice. Reply text is sent to ElevenLabs; transcription and speaker ID never leave the machine.

After changing the voice, run the Home Assistant action `tts.clear_cache`: the integration's short acknowledgements ("Working on it.") are cached by Home Assistant and would otherwise keep the old voice.

### 3. Start and smoke-test

    uv run house-intent-speech

The service listens on `127.0.0.1:8765` (change it with `--port`). In another terminal:

    curl http://127.0.0.1:8765/healthz
    export SPEECH_KEY=<one of your keys>
    curl -H "Authorization: Bearer $SPEECH_KEY" http://127.0.0.1:8765/v1/models

For a full round trip, record yourself saying "Turn on the kitchen light." and convert it to the format the API accepts:

    ffmpeg -i recording.m4a -ac 1 -ar 16000 -c:a pcm_s16le command-16k.wav
    uv run python scripts/speech_smoke.py --input command-16k.wav --timeout 900

The smoke test transcribes the command, synthesizes a reply, transcribes the reply back to check it is intelligible, and saves it to `.runtime/reply.wav`. Play it with `afplay .runtime/reply.wav`. Run it again once the models are warm to see real latency.

### 4. Put TLS in front

The integration only talks HTTPS, and the speech service itself only serves plain HTTP on loopback. Put [Caddy](https://caddyserver.com) in front of it, even when Home Assistant runs on the same machine.

Edit `deploy/speech/Caddyfile`:

- `bind`: the address Caddy listens on. Use the Mac's LAN address, or `127.0.0.1` if Home Assistant runs on the same Mac.
- `remote_ip`: the exact addresses allowed to connect, such as your Home Assistant host. Everything else gets 403.
- The site address: a name that resolves to the Mac, such as `speech.home.arpa`. Add it to your router's DNS. `.local` names often fail inside the Home Assistant container.

Then:

    caddy validate --config deploy/speech/Caddyfile
    caddy run --config deploy/speech/Caddyfile

`tls internal` makes Caddy issue its own certificate. Its root certificate is at `$(caddy environ | sed -n 's/^caddy.AppDataDir=//p')/pki/authorities/local/root.crt`, for the same user that runs Caddy. Copy only `root.crt` to the Home Assistant host, for example into `/config/house-intent/speech-ca.crt`, and keep the CA private key on the Mac. Check from the Home Assistant host:

    curl --cacert speech-ca.crt https://speech.home.arpa:8443/healthz

Never use `curl -k`, and never turn off certificate checks in the integration.

### 5. Run it unattended

Copy `deploy/speech/com.house-intent.speech.plist`, replace `/ABSOLUTE/REPO` and `/ABSOLUTE/HOME`, create the checkout's `logs/` directory, and load it:

    cp deploy/speech/com.house-intent.speech.plist ~/Library/LaunchAgents/
    plutil -lint ~/Library/LaunchAgents/com.house-intent.speech.plist
    launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.house-intent.speech.plist

For Caddy, copy your edited Caddyfile to Homebrew's Caddy config and run `brew services start caddy` as the same user. Both run as per-user LaunchAgents, so they start when that user logs in. Turn on automatic login if that suits the Mac's physical security, and stop the Mac from sleeping (System Settings > Energy > Prevent automatic sleeping when the display is off).

### 6. Connect Home Assistant

In Home Assistant, add or reconfigure the House Intent integration and fill in:

- Speech service URL: `https://speech.home.arpa:8443`
- Speech API key: one of the keys from `SPEECH_API_KEYS`
- Speech CA certificate file: the path to `root.crt` inside the Home Assistant container

The integration then adds a speech-to-text and a text-to-speech entity. In Settings > Voice assistants, create or edit an assistant: choose House Intent's agent ("Jev") as the conversation agent and the two House Intent speech entities for STT and TTS.

To stream replies, set `SPEECH_STREAMING_ENABLED=true`, restart the speech service, then turn on streaming in the integration's options. With streaming, the speaker starts on the first sentence while the rest of the answer is still being written. Check playback on your own satellites before you rely on it.

## Serve other machines on the LAN

Running speech on a separate machine needs no code changes, only the TLS setup above:

- Give the Mac and its clients DHCP reservations, and use Ethernet if you can.
- Bind Caddy to the Mac's LAN address and list only the Home Assistant host in `remote_ip`. If Home Assistant runs in a container with bridge networking, check which source address actually arrives.
- Don't forward ports, expose the service publicly, or allow UPnP mappings.
- If the client is outside your LAN, use a restricted [Tailscale](https://tailscale.com) connection instead of the LAN address. Don't fall back to plain HTTP.

The service runs one inference at a time across STT and TTS, and answers 429 when busy. The integration retries busy answers briefly, which suits one household. Keep the client list small.

To rotate a key, add the new key to `SPEECH_API_KEYS`, update the client, remove the old key, and restart.

## Use another speech provider

Leave the speech fields in the House Intent integration empty. The integration then adds only the conversation agent, and you pick STT and TTS in the Assist pipeline from anything Home Assistant offers:

- [Home Assistant Cloud](https://www.nabucasa.com) speech, no local hardware needed.
- Cloud integrations such as OpenAI or Google Cloud.
- Local [Wyoming](https://www.home-assistant.io/integrations/wyoming/) services such as faster-whisper for STT and Piper for TTS. These run on Linux, including on the Home Assistant host.

Commands, confirmations and answers work the same. Two features need the House Intent speech service: streamed replies, and the speaker ID that tells House Intent which household member spoke. Without speaker IDs, a command typed or spoken in the Home Assistant app still belongs to that app's user, but a command at a voice satellite has no known speaker, so requests such as "what's on my calendar" have no person to go on.

You can switch later: add the speech service URL and key in the integration, and point the Assist pipeline at the House Intent speech entities.

## Bring your own server

Any server that implements the [speech API](speech-contract.md) works in place of the bundled one, for example a Linux machine with a GPU running other models. In short:

- `POST /v1/audio/transcriptions` takes a 16 kHz mono 16-bit WAV and returns `{"text": "..."}`, optionally with `speaker_id`.
- `POST /v1/audio/speech` takes `{"input": "..."}` and returns a 24 kHz mono 16-bit WAV.
- `GET /v1/models` lists `stt` and `tts`, and advertises streaming if supported.
- Every `/v1` request needs the bearer key, over HTTPS with a certificate the integration trusts.

The engines in `src/house_intent/speech/engines.py` are small; adding a backend there and keeping the HTTP layer is often the easier path. `scripts/speech_streaming_integration.py` checks the whole streaming path, from the bridge through the integration's client to the speech service, over TLS on loopback with fake engines.

## Troubleshooting

- **The integration keeps retrying setup.** Home Assistant could not reach the bridge or the speech service, or did not trust its certificate. The log names which one. Run the `curl --cacert ... /healthz` check from the Home Assistant host. If the speech machine is down for a while, clear the speech fields to keep the conversation agent running.
- **401** means a missing or wrong key. **403** comes from Caddy: the client's address is not in `remote_ip`.
- **The first request is slow.** Models download and load on first use. Run the smoke test once after each restart, or before enabling streaming.
- **503** means a model failed to load. The service's error log records the exception type, without audio, transcripts or keys.
- **Memory pressure on a 16 GB Mac.** Keep one service with one worker, and don't run a large local LLM beside it. A stuck GPU job needs a service restart.

The service logs no audio, transcripts or keys, and deletes each uploaded WAV after transcribing it. Optional command captures stay in `.runtime/captures/` with owner-only permissions; see [speaker identification](speech-speakers.md).

### Measuring speech latency

Run `python3 scripts/speech_latency.py logs/speech-error.log` in the speech checkout.
The CLI writes one UTC `speech_timing` record per transcription or synthesized phrase to stderr.
A streamed answer can contain multiple phrases. Each ElevenLabs phrase is one provider attempt.
First audio measures the interval from synthesis start to the first usable PCM chunk on the speech
host. It excludes the conversation agent, satellite buffering and playback. Total synthesis time
can include downstream backpressure. Successful fallback timing includes the failed cloud attempt.
The report separates cancellations, errors and fallback attempts from successful provider timings.

Transcription time includes WAV preparation. Speaker wait measures only the additional time after
transcription finishes. Worker totals exclude microphone capture, end-of-speech detection and upload.
The timing records contain no audio, text, speaker identifiers or credentials.

For Home Assistant capture timing, merge the following into `configuration.yaml` and restart HA.

```yaml
logger:
  logs:
    custom_components.house_intent.timing: info
```

Each STT request emits one `voice_capture` JSON record in the HA log. Check
`docker logs --timestamps --since 24h homeassistant 2>&1 | grep voice_capture`.
Compare `capture_ms` (wall time), `audio_ms` (original PCM duration) and `stt_ms` (transcription round trip).
The record includes status and, on success, word count. It omits text, audio and identity.
An `eou` endpoint means HA accepted a signal at audio position `signal_ms` and
kept another `lag_ms` of original audio. `assist` means normal completion with no signal.
The adapter logs `stop_reason` as `silence` or `limit` when its segmenter ends capture.
Other values explain fallback, including disabled detection, stale or late signals,
backlog, timeout, HTTP refusal, invalid replies and disconnects.
Compare timestamps with Assist pipeline traces for intent and playback stages and
Mac timing records for provider latency. Early stopping leaves the remainder unheard,
so these metrics alone cannot verify a cutoff or measure the time saved on a live turn.


## Trial of noise-gated end-of-utterance detection

House Intent STT runs Home Assistant's voice command segmenter with a 30-second
recording limit and the default 700 ms silence threshold. The satellite's **Finished
speaking detection** selection does not override this threshold. A separate authenticated WebSocket sends microphone audio to the Mac. Parakeet v3 still transcribes
the original recording once, through the point where listening stops. Speaker matching uses that
same recording. The noise gate affects only the detector. The detector never sends text to Jev.

**Risk of cutting off a request.** A pause before a qualification such as “except the bedroom”
can drop that qualification. In a replay of 188 nonempty clips the gate stopped 67 early.
Parakeet v3 produced 51 matching and 16 changed transcripts on those clips. Nine had at least
two fewer words. Median savings across all clips were zero. See the [offline benchmark](../scripts/eou/README.md).
This is an opt-in experiment for short commands. Leave it off if missing a later clause would
change an action in an unacceptable way.

### Enable on Apple silicon

Use macOS 14 or newer with Swift 6.2+, the speech environment with Torch (provided by the
`speech-speakers` extra), and the same macOS account that runs the service. From the project root:

```sh
swift build --package-path scripts/eou -c release
mkdir -p .runtime
curl -fsSL https://raw.githubusercontent.com/snakers4/silero-vad/master/src/silero_vad/data/silero_vad.jit -o .runtime/silero.jit
echo '07b3e9d41c520f59db3ca3f38fb944eb87e641bc3108ba14254f062b3fd9b24a  .runtime/silero.jit' | shasum -a 256 -c -
scripts/eou/.build/release/Probe --signal-only </dev/null
```

Verify the checksum and wait for the helper to report ready. Its first run downloads the
FluidAudio 160 ms Core ML models. Set `SPEECH_EOU_HELPER` and `SPEECH_EOU_SILERO` in
`~/.config/house-intent/speech.env` to the absolute paths of the built executable and verified
weights. Restart the speech service, then install the updated Home Assistant integration and
restart Home Assistant. On later configuration changes just reload its House Intent entry after
restarting speech. The authenticated models endpoint reports `capabilities.eou.enabled`.
This feature is independent of the streamed reply toggle. The speech service records
`eou_signal` with UTC time and audio duration when it sends a stop hint. A hint can arrive
too late for Assist to use it.

### Disable or troubleshoot

Remove or comment out `SPEECH_EOU_HELPER`, restart the speech service, and reload the
integration. The 30-second segmenter remains active. Missing models, a busy detector,
a stale signal or an interrupted connection leave Assist listening normally. A cutoff that has
already been accepted cannot be undone. To investigate one, note the time, room, what was said
and which words the agent missed.

### Future option: speculative transcription

Use the signal to start a provisional transcription while Assist continues listening through the
normal silence window. If speech resumes, discard that draft and transcribe the complete audio.
Keep provisional text out of Jev, device actions, memory and confirmation handling. Compare drafts
against complete recordings before enabling reuse, since changing even trailing audio can change
the transcript. This alternative is not active in the trial.

See the [optional Hermes audio adapter and compact catalog](hermes-voice.md) for the Astra trial, privacy boundaries and rollback.
