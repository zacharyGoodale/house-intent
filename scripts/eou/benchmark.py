"""Replay local capture directories. Only aggregate counters leave this process."""
import argparse
import base64
from collections import Counter
import json
from pathlib import Path
import re
from statistics import median
import subprocess
import tempfile
import wave

import numpy as np
import torch

from house_intent.speech.app import Settings
from house_intent.speech.engines import Engines


def words(text):
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def exchange(process, message=None):
    if message is not None:
        process.stdin.write(message + b"\n")
        process.stdin.flush()
    for line in process.stdout:
        if line.startswith(b"{"):
            return json.loads(line)
    raise RuntimeError("EOU helper exited")


def stream(process, pcm):
    if not exchange(process, b"reset").get("reset"):
        raise RuntimeError("EOU reset failed")
    # Match incoming audio time, not encoder frame indices. Give late signals
    # another two seconds of zero PCM, never counted as part of the recording.
    padded = pcm + bytes(64000)
    for offset in range(0, len(padded) - 2559, 2560):
        result = exchange(process, base64.b64encode(padded[offset:offset + 2560]))
        if result["eou"]:
            return offset // 32 + 80, words(result["text"])
    return None, words(result["text"])


def voice_scores(vad, pcm):
    samples = np.frombuffer(pcm + bytes(64000), "<i2").astype("float32") / 32768
    vad.reset_states()
    return vad.audio_forward(torch.from_numpy(samples), 16000).flatten().tolist()


def shortened(engine, pcm, stop, path):
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(pcm[:stop * 32])
    return words(engine.transcribe(path))


@torch.no_grad()
def benchmark(process, files, engine, vad, temp):
    counts = Counter()
    delays = []
    guarded = []
    for path in files:
        with wave.open(str(path)) as wav:
            if wav.getparams()[:3] != (1, 2, 16000):
                raise ValueError("Expected 16 kHz mono PCM16")
            pcm = wav.readframes(wav.getnframes())
        ref = words(engine.transcribe(path))
        stop, transcript = stream(process, pcm)
        if not ref:
            counts["blank_baseline"] += 1
            counts["output_on_blank"] += bool(transcript)
            continue
        counts["nonempty"] += 1
        counts["text_match"] += transcript == ref
        scores = voice_scores(vad, pcm)
        end = max((32 * (i + 1) for i, score in enumerate(scores) if score >= 0.5), default=None)
        # Offline estimate only. Allow another 320 ms for a speaker to resume.
        if end is not None:
            saving = 0
            if stop and stop + 320 < min(len(pcm) / 32, end + 700):
                if max(scores[stop // 32:(stop + 320) // 32]) < 0.5:
                    if stop + 320 < end - 80:
                        counts["guarded_early"] += 1
                    else:
                        saving = min(len(pcm) / 32, end + 700) - stop - 320
            guarded.append(saving)
        if stop is None:
            counts["no_endpoint"] += 1
            continue
        if end is not None:
            delays.append(stop - end)
            counts["within_700ms_after_voice"] += 0 < stop - end < 700
        if stop * 32 < len(pcm):
            counts["before_recording_end"] += 1
            cut = shortened(engine, pcm, stop, temp)
            counts["unchanged_when_cut"] += cut == ref
            counts["lost_two_or_more_words"] += len(ref) - len(cut) >= 2
    return dict(counts, guarded_samples=len(guarded), guarded_faster=sum(v > 0 for v in guarded),
                guarded_median_ms=median(guarded) if guarded else None,
                delay_samples=len(delays), median_delay_ms=median(delays) if delays else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", type=Path)
    parser.add_argument("silero", type=Path)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--mode", choices=["160", "320"], nargs="+", default=["160", "320"])
    args = parser.parse_args()
    files = sorted(args.captures.rglob("*.wav"))[:args.limit]
    if not files:
        parser.error("No WAV files found")
    torch.set_num_threads(1)
    vad = torch.jit.load(str(args.silero)).eval()
    engine = Engines(Settings(()))
    helper = Path(__file__).parent / ".build/release/Probe"
    for mode in args.mode:
        with tempfile.TemporaryDirectory() as tmp, subprocess.Popen(
            [helper, mode], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        ) as process:
            if not exchange(process).get("ready"):
                raise RuntimeError("EOU helper failed to load")
            result = benchmark(process, files, engine, vad, Path(tmp) / "cut.wav")
            print(json.dumps({"mode": mode, **result}), flush=True)


if __name__ == "__main__":
    main()
