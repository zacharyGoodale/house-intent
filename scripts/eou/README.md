# Local streaming endpoint benchmark

Run on an Apple silicon Mac with Swift 6.2+, the speech service's Python environment (including Torch), and the Parakeet v3 model cache. The helper uses FluidAudio's 160 ms and 320 ms Core ML models. It disables the optional extra debounce so we can measure the earliest endpoint the manager reports. The first run downloads the models. Audio stays on the Mac. The helper exchanges audio and partial text over pipes, so run it through the Python driver, which prints only aggregate counts. No Home Assistant commands run.

From the repository root, set `CAPTURES` to the directory of saved 16 kHz mono PCM16 WAVs and use the speech service's `HF_HOME`.

```sh
swift build --package-path scripts/eou -c release
curl -fsSL https://raw.githubusercontent.com/snakers4/silero-vad/master/src/silero_vad/data/silero_vad.jit -o scripts/eou/.build/silero.jit
echo '07b3e9d41c520f59db3ca3f38fb944eb87e641bc3108ba14254f062b3fd9b24a  scripts/eou/.build/silero.jit' | shasum -a 256 -c - &&
.venv/bin/python scripts/eou/benchmark.py "$CAPTURES" scripts/eou/.build/silero.jit
```

Use `--limit 6` for a smoke test or `--mode 160` for one configuration.

## M4 replay

There were 200 recordings, including repeated clips. Parakeet v3 reproduced all 200 stored transcripts after lowercasing and extracting alphanumeric words. Twelve were empty. The following counts use the remaining 188. These are comparisons with the current recognizer, not human-labeled accuracy.

| Observation | 160 ms | 320 ms |
|---|---:|---:|
| Endpoint reported with up to 2 s of added silence | 107 | 96 |
| Median delay from estimated last speech, among detections | 1,360 ms | 1,872 ms |
| Streaming text matched v3 at the first endpoint or replay limit | 41 | 51 |
| Stopped before the original WAV ended | 38 | 10 |
| Of those, same v3 transcript after cutting at the endpoint | 29 | 10 |
| Of those, v3 lost at least two words | 5 | 0 |

The helper receives 80 ms blocks as fast as it can process them. Delay uses the amount of audio delivered when the first endpoint arrived, excluding network and computation. Silero's last 32 ms frame at probability ≥ 0.5 estimates the end of speech. It can include background speech or miss soft words. The recordings have variable amounts of trailing audio, so their duration is not a measurement of today's Home Assistant timeout.

The guarded estimate waits 320 ms after a signal, rejects it if Silero hears speech in that window, and caps the potential saving at the earlier of the WAV end or estimated last speech plus 700 ms. Signals over 80 ms ahead of the last speech after that wait count as early and receive no savings. Of 179 nonempty clips with a speech estimate, only six improved with the 160 ms model and none improved with the 320 ms model. Both had zero median savings. These results motivated testing EOU as a signal only.

## Using only the endpoint signal

Run `.venv/bin/python scripts/eou/signal_only.py "$CAPTURES" scripts/eou/.build/silero.jit` with `pymicro-vad==1.0.1` and `pyspeex-noise==1.0.2` available in the benchmark environment. Use one process to keep memory use down. The 160 ms EOU model only suggests when to stop. Parakeet v3 transcribes the original samples through that point. We compare with v3 on the complete recording, keeping the recording's end if there is no usable signal. In a separate check, replaying the installed Home Assistant segmenter with an extra silent frame at the end reproduced the recorded boundary for 194 of 200 clips.

Only the detector hears the processed audio. The gate replaces low-probability speech frames with zeros after 96 ms of quiet, once speech has started. Speex uses -30 dB suppression. Both use past and current frames only. The stricter variants accept a signal only if it occurs from 160 ms before the start of the first qualifying quiet interval through the cutoff. Both MicroVad and Silero must agree on quiet. The 448 ms point is evaluated on the next 10 ms tick, so reported audio removed can exceed available time by 2 ms. Processing and transport time are excluded.

| Detector input | Quiet required | Earlier stops / 188 | Changed transcripts | At least two fewer words |
|---|---:|---:|---:|---:|
| Original | None | 38 | 9 | 5 |
| Gate | None | 67 | 16 | 9 |
| Speex | None | 45 | 14 | 9 |
| Original | 320 ms | 11 | 2 | 0 |
| Gate | 320 ms | 18 | 1 | 0 |
| Speex | 320 ms | 8 | 1 | 0 |
| Original | 448 ms | 11 | 0 | 0 |
| Gate | 448 ms | 17 | 2 | 0 |
| Speex | 448 ms | 9 | 1 | 0 |

Median time saved across all 188 was zero in every variant. The original audio with a 448 ms check removed a median of 202 ms among the 11 early stops. These represented nine distinct recordings from one day and seven distinct transcript strings. The result needs independent validation before live use. These figures are from offline replay.
