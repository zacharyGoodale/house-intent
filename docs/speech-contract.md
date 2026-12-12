# Speech service API, version 1

This is the HTTP contract between the Home Assistant integration and a speech service. The bundled service (`house-intent-speech`) implements it; any other server that implements it can replace it. Examples use `https://speech.home.arpa:8443`; the address is configurable. clients must verify its certificate. All `/v1/*` requests require `Authorization: Bearer <api-key>`. No browser CORS access. Each consumer gets a separate key, configured as a comma-separated server allowlist.

## Transcription

`POST /v1/audio/transcriptions`, multipart form: `file` required, `model` optional. Only RIFF WAV, uncompressed signed PCM16, mono, 16000 Hz. Maximum 60 seconds, 2 MiB file; entire HTTP request limited to 3 MiB. `model` omitted or `stt` selects the configured backend. The configured exact model ID is also accepted. Other IDs return 400. Successful JSON: `{"text":"Turn on the kitchen light."}`. Empty recognition returns `{"text":""}`. This is a complete utterance API; client performs microphone capture and endpointing.

## Synthesis

`POST /v1/audio/speech`, JSON: `{"input":"The kitchen light is on.","voice":"default","model":"tts","response_format":"wav"}`. `input` is required, 1–1000 nonblank characters. Other fields may be omitted. `voice` omitted or `default` selects the locally configured Kokoro preset (default `af_heart`) or Chatterbox reference voice; arbitrary names/paths/URLs are rejected. `model` omitted, `tts`, or exact configured TTS model ID; `response_format` only `wav`. Successful response: `Content-Type: audio/wav`, RIFF WAV signed PCM16 mono **24000 Hz**. This endpoint returns a complete response; the separate streaming endpoint is opt-in. Output capped at 120 seconds.

## Discovery and liveness

`GET /healthz` unauthenticated: `{"status":"ok"}`. This confirms HTTP liveness only.

`GET /v1/models` authenticated: `{"data":[{"id":"stt","backend":"parakeet","model":"mlx-community/parakeet-tdt-0.6b-v3","loaded":false},{"id":"tts","backend":"kokoro","model":"mlx-community/Kokoro-82M-bf16","loaded":false}]}`. Loaded flags indicate cached model state, not a completed hardware smoke test. First inference loads/downloads models; preload before production.

## Errors, capacity, and privacy

Errors use `{"detail":"..."}` (FastAPI schema validation 422 uses its standard detail list). 401 missing/bad token; 400 unsupported model/voice/audio; 413 payload/duration/output limit; 422 malformed JSON/form; 429 inference already in progress (`Retry-After: 1`); 503 engine unavailable. One inference globally across STT/TTS, no queue. Clients serialize a voice turn and retry 429 with bounded backoff. Recommended timeout: 180 seconds during cold start, 60 seconds once warm. Disconnect does not cancel GPU work. Inference remains busy until the worker finishes even if the caller disconnects. No transcript/audio/token request logging; temporary uploaded WAV deleted after inference.

Loopback HTTP at `127.0.0.1:8765` is only for local Caddy. LAN transport uses TLS plus bearer keys and a firewall/router allowlist. Do not expose plaintext bearer tokens on LAN, forward ports, or disable client TLS validation. The House Intent integration is the HA adapter for this contract; it is not a Wyoming service.


## Phrase streaming (version 1, opt-in)

Enable `SPEECH_STREAMING_ENABLED=true` with Kokoro. Chatterbox remains unsupported
for this endpoint. Authenticated `/v1/models` advertises
`capabilities.speech_stream` with `enabled`, `version:1`, `path`, `format`, `rate`
and `channels`. Existing `data` model entries are preserved.

Connect to `wss://speech.home.arpa:8443/v1/audio/speech/stream` with the existing
Bearer header and verified TLS. Browser Origin headers and URL query parameters
are rejected. Authenticate before upgrade. Disabled/unsupported/authentication
failures reject upgrade; a busy service accepts only to send
`{"type":"error","code":"busy"}` and closes with code 1013. Retry only explicit
busy rejection, with bounded backoff. Never reconnect/replay accepted audio.

One connection carries one reply. JSON examples (all messages require `type`):

```json
{"type":"start","version":1,"request_id":"opaque-turn-id","model":"tts","voice":"default"}
{"type":"ready","version":1,"format":"pcm_s16le","rate":24000,"channels":1,"max_phrase_chars":240,"phrase_credit":2}
{"type":"phrase","seq":0,"text":"The kitchen light is on."}
{"type":"phrase_start","seq":0}
```

The server next sends raw binary PCM16 signed little-endian mono 24 kHz frames,
with even lengths and maximum 2400 bytes (50 ms), followed by:

```json
{"type":"phrase_end","seq":0,"samples":24000}
{"type":"credit","available":2}
```

The client can send more sequential phrases, and eventually
`{"type":"finish"}`. The server drains accepted phrases then sends
`{"type":"done","total_samples":24000}` and closes. `finish` can be sent while
phrases are pending; no further phrases or second finish are accepted. An empty
finished session is a valid zero-sample completion.

`{"type":"cancel"}` may be sent at any time after `ready`, including after
`finish`. The server drops unsent work and sends `{"type":"cancelled"}`. Audio
already sent cannot be retracted. In-flight GPU work finishes safely before
another request may enter inference. EOF without a terminal `done`, `cancelled`
or `error` is a failure. Error frames expose only a bounded code: `busy`,
`invalid_start`, `invalid_message`, `invalid_phrase`, `invalid_state`,
`credit_exceeded`, `text_limit`, `audio_limit`, `engine_unavailable`, or `timeout`.
Audio already delivered on error is partial; do not replay the reply or action.

`request_id` is 1–128 characters. Model is `tts` or the configured exact model
name; voice is `default`. Optional model/voice defaults match HTTP. Phrase `seq`
starts at integer zero, increments by one and never repeats. Each phrase is
1–240 nonblank characters. Total text is limited to 4000 characters; total
PCM is capped at 120 seconds. Unknown fields and binary client input are rejected.
Messages are at most 8192 UTF-8 bytes. The packaged CLI additionally limits the
WebSocket transport to 8192 bytes per message and four queued messages, with
compression disabled. Custom uvicorn launchers must preserve these transport
limits and use one worker.

`phrase_credit:2` is the maximum **outstanding** phrases, including the active
one. The client increments outstanding when it sends a phrase, and decrements
only on its matching `phrase_end`. Never blindly reset local credit from
`credit.available`: that server snapshot may cross newly sent phrases. Binary
frames belong to the most recent unmatched `phrase_start`; phrases never interleave.

A session reserves the one global STT/TTS admission slot until completion,
cancellation, timeout, or disconnect **and** its last worker has exited. HTTP
STT/TTS return 429 during that reservation; other streaming sessions receive
`busy`. This conservative first implementation favors uninterrupted replies over
interleaving STT between phrases. Idle sessions do not occupy the MLX worker,
but reserve admission for at most 15 seconds without input. After `finish`,
input-idle timeouts stop while the last audio drains; the 120-second wall-clock
session deadline still applies. Cold model loads may exceed this deadline;
prewarm via existing HTTP synthesis before enabling streaming. Future fair
scheduling would need a coordinated contract change and capacity measurements.

PCM output queue holds at most 20 frames (one second), plus the backend's current
segment and one pending queue insertion. Sending stalls timeout after 10 seconds;
producer queue waits poll cancellation every 100 ms. All model loading,
generation, iteration, conversion and generator closing happen on the one
inference thread. Cancellation takes effect between backend yields; it cannot
interrupt a running MLX operation. Caddy's existing reverse proxy upgrades
WebSockets; retain its certificate and IP controls. Verify TLS, proxy close
propagation, and actual HA playback in the host end-to-end smoke test.

## Optional command collection

`SPEECH_CAPTURE_AUDIO=true` saves accepted STT WAVs and review metadata (UTC
timestamp, duration, transcript when available, and unconfirmed speaker fields)
under `SPEECH_CAPTURE_DIR` (default `.runtime/captures/`). Each private recording
directory contains `audio.wav` and `metadata.json`. Collection is off by default
and does not change HTTP responses or streaming behavior. It runs inside the
admitted worker and preserves accepted audio after STT failure or cancellation.
Unauthorized, invalid, and busy/rejected requests are not captured.

`SPEECH_CAPTURE_MAX_FILES` defaults to 200 recording directories. Reaching the
limit skips new captures while preserving old ones. Write failures do not break
transcription; warnings contain no private contents. Use a dedicated owner-only
directory (mode 0700); files have mode 0600. Restart after changing flags.
Capture applies to all admitted STT clients. Confirm the speaker of each clip
before using it for enrollment; collection never trains profiles automatically.

## Optional speaker identification

Setting SPEECH_SPEAKER_PROFILES enables a separate CPU worker to identify the
speaker in parallel with transcription. Successful STT responses add speaker_id
with the enrolled ID or null when uncertain, too brief, silent, or the matcher
fails. Empty transcripts have no speaker. When disabled, the response stays
text-only. Audio and admission remain held until both workers finish, including
STT failure or cancellation. The speaker model warms before startup completes;
/v1/models adds a speaker entry and keeps the existing streaming capabilities.
See [enrollment and calibration](speech-speakers.md) for profile creation,
thresholds, and downstream integration limits.

## Optional endpoint hint v1

An authenticated `GET /v1/models` may advertise `capabilities.eou` with `enabled: true`,
`version: 1` and `path: "/v1/audio/eou"`. Connect once per turn using WSS with the same
bearer header and TLS checks as speech streaming. Redirects, browser origins and query strings
are forbidden. Only one detector stream is admitted at a time, independently of the STT/TTS worker.

Send binary 1,024-byte mono PCM16 little-endian frames at 16 kHz (32 ms). Wait for one JSON
reply per frame, e.g. `{"frame":1,"stop":false}`. Frame numbers start at 1. A true stop
ends the stream. A stream is bounded to 1,875 frames with a five-second idle timeout.
The gate starts after speech probability reaches 0.5. After three consecutive frames below
0.1, further quiet frames are zeroed until activity resumes. Gated audio feeds the detector in
80 ms blocks, with no extra debounce. The client keeps the original PCM. It ignores stale
hints more than 160 ms behind the capture, abandons detection if the queue fills or replies
stall, and closes the stream when Assist ends. It then sends the original buffered recording
once via the standard transcription endpoint. No transcript, credentials or audio contents are
logged by the detector.
