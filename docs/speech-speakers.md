# Speaker identification

The optional CPU Resemblyzer model identifies one enrolled speaker per complete
utterance while Parakeet/Whisper transcribes the same WAV on its existing MLX
worker. The response adds `speaker_id`, or `null` when uncertain. This is speaker
matching, not voice authentication or diarization. A recording/replay can match
a speaker; downstream authorization must retain its existing user permissions.

## Recordings

For each person, record three separate clips of 15–30 seconds, with different
sentences. Speak naturally using the normal microphone and room. Record one
person at a time, without music or other voices. Use two clips for enrollment;
keep the third separate for testing. Additional held-out short household
commands and a consenting unfamiliar speaker help calibrate unknown rejection.

Keep recordings and profiles inside the ignored `.runtime/` directory. Use
stable lowercase speaker IDs such as `alex` and `sam`, separate from display
names. The service only reads the generated profile file; source recordings
are not required at runtime and are not committed.

The enrollment tool expects PCM16 mono 16 kHz WAV, the same format as STT. For
Voice Memos M4A or other formats, convert locally with the installed FFmpeg:

```sh
mkdir -p .runtime/recordings
ffmpeg -i alex-1.m4a -ar 16000 -ac 1 -c:a pcm_s16le .runtime/recordings/alex-1.wav
```

## Enroll and check

Use the project's uv configuration; it replaces Resemblyzer's legacy WebRTC
dependency with the maintained, equivalent `webrtcvad-wheels` import and uses
stdlib `typing`. The existing MLX dependency versions stay locked.

```sh
uv sync --locked --extra speech-mac --extra speech-speakers

uv run --no-sync house-intent-speech-speakers --profiles .runtime/speakers.npz \
  --enroll alex .runtime/recordings/alex-1.wav .runtime/recordings/alex-2.wav

uv run --no-sync house-intent-speech-speakers --profiles .runtime/speakers.npz \
  --enroll sam .runtime/recordings/sam-1.wav .runtime/recordings/sam-2.wav

uv run --no-sync house-intent-speech-speakers --profiles .runtime/speakers.npz \
  .runtime/recordings/alex-3.wav .runtime/recordings/sam-3.wav
```

Enrollment requires at least one second of voiced audio per file and ten
seconds across at least two separate files, so short command samples can be
combined. It averages
normalized embeddings across the enrollment clips, adds or replaces that
speaker while preserving everyone else, and atomically writes an owner-only
profile file. Profiles use NumPy arrays loaded without pickle. The check command
prints each match and cosine similarities; these scores are not probabilities.

Defaults require similarity >= 0.70 and a lead >= 0.10 over the next enrolled
speaker. With one enrolled person only the similarity gate applies. These are
initial values, not a calibrated accuracy claim. Use `--threshold` and `--margin`
when checking held-out samples, including unfamiliar voices. Raise gates to
reduce incorrect assignments; return unknown rather than force a nearest match.
Less than one second of audio remaining after silence trimming returns unknown.
Noise, brief commands, overlapping voices, and changed microphones can reduce
accuracy; more enrollment audio does not guarantee a clear match.

Once held-out checks are acceptable, add to the service's private `.env`:

```dotenv
SPEECH_SPEAKER_PROFILES=/absolute/path/to/.runtime/speakers.npz
SPEECH_SPEAKER_THRESHOLD=0.70
SPEECH_SPEAKER_MARGIN=0.10
```

Restart the service after enabling or updating profiles; each process loads its
profile snapshot at startup. The CPU model and feature extraction warm before
the service accepts requests. No enrollment HTTP endpoint is exposed.

## Collect normal commands instead of separate recordings

Set `SPEECH_CAPTURE_AUDIO=true` in the service's private `.env` and restart.
Every authenticated, validated, admitted transcription request is saved locally
in `.runtime/captures/capture-<UTC time>-<random ID>/` as `audio.wav` and
`metadata.json`. This works before anyone is enrolled. Defaults:

```dotenv
SPEECH_CAPTURE_AUDIO=false
SPEECH_CAPTURE_DIR=.runtime/captures
SPEECH_CAPTURE_MAX_FILES=200
```

The flag covers all accepted STT clients, so collect when the intended speakers
are using the assistant. Metadata includes the transcript when available,
duration, UTC timestamp, `speaker_id:null`, and an optional
`suggested_speaker_id`. A recognition suggestion is never a confirmed training
label. Identify who spoke each selected command before enrolling it; keep some
commands separate for testing. No profiles are automatically updated.

The WAV files are already in the correct enrollment format. Pass the selected
`audio.wav` paths to the existing `--enroll` command. Use at least two recordings
and ten seconds of voiced speech in total; each file must have at least one
second of voiced speech. Very short yes/no commands may be unsuitable.

Collection stops saving new clips at the limit, preserves old ones, and logs a
content-free warning. Remove reviewed recordings or raise the limit deliberately
to continue. `SPEECH_CAPTURE_MAX_FILES` counts recording directories, not the
two files within each. With the existing 2 MiB upload limit, 200 clips use at
most about 400 MiB plus metadata/filesystem overhead. Capture write failures
preserve transcription and report only the error type. Accepted utterances are
also captured after STT failure or caller cancellation, when possible. Set the
flag back to `false` and restart to stop collection; existing samples remain.
Directories are owner-only and files have mode 0600. No audio or transcript is
written to application logs.

## Transcription response

Clients receive, for example:

```json
{"text":"Turn on the kitchen lights.","speaker_id":"alex"}
```

When disabled, the existing text-only contract remains unchanged. When enabled,
empty/silent/brief/uncertain speech and runtime speaker errors yield
`speaker_id: null`. Audio/transcript/profile contents and IDs are not logged.
STT failure still returns the existing error, after the speaker worker finishes
and the temporary audio can be removed safely.

The House Intent integration keeps `speaker_id` with the transcript and sends it
to the bridge, which uses it as the speaking household member. An uncertain
match (`null`) leaves the speaker unknown; House Intent does not guess.

## Apple M4 latency benchmark, October 2026

Twenty warm runs per mode per clip, mixed execution order, Parakeet MLX 0.5.3,
MLX 0.32.3 and Resemblyzer 0.1.4 on CPU with two Torch threads. Timings include
local audio loading/preprocessing and exclude upload/HTTP. Synthetic macOS
voices demonstrate matching and latency, not accuracy on household recordings.

| Clip | STT only median / p95 | Speaker only median / p95 | Sequential median / p95 | Parallel median / p95 |
| --- | ---: | ---: | ---: | ---: |
| 1.30 s | 132.42 / 146.11 ms | 7.49 / 7.85 ms | 139.78 / 151.96 ms | 134.94 / 148.32 ms |
| 3.62 s | 179.33 / 182.10 ms | 20.12 / 21.23 ms | 200.19 / 204.16 ms | 183.65 / 185.81 ms |

These are exploratory measurements, not production guarantees. Parallel added
about 2.5–4.3 ms to the median versus STT alone. Synthetic held-out queries
matched their own profiles (~0.94 similarity), with cross-speaker similarity
~0.54–0.57. Transcripts and match results stayed consistent during parallel runs.
Real recordings, unfamiliar speakers, and longer/noisy inputs remain required
for household calibration.
