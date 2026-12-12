"""Evaluate EOU stop hints using Parakeet v3 on the original PCM. No live commands."""
import argparse
import base64
from collections import Counter
import json
from pathlib import Path
from statistics import median
import subprocess
import tempfile
import wave

import numpy as np
import torch
from pymicro_vad import MicroVad
from pyspeex_noise import AudioProcessor

from benchmark import exchange, shortened, words
from house_intent.speech.app import Settings
from house_intent.speech.engines import Engines


def scores_for(vad, pcm):
    vad.reset_states()
    samples = np.frombuffer(pcm, "<i2").astype("float32") / 32768
    return [vad(torch.from_numpy(samples[i:i+512]), 16000).item()
            for i in range(0, len(samples) - 511, 512)]


def detector_audio(pcm, scores, mode):
    # All variants use the same complete 32 ms input frames, without future padding.
    raw = pcm[:len(scores) * 1024]
    if mode == "raw":
        return raw
    if mode == "speex":
        processor = AudioProcessor(0, -30)
        return b"".join(processor.Process10ms(raw[i:i+320]).audio
                        for i in range(0, len(raw) - 319, 320))
    gated = bytearray(raw)
    seen = False
    quiet = 0
    for i, score in enumerate(scores):
        seen |= score >= .5
        quiet = quiet + 1 if score < .1 else 0
        if seen and quiet > 3:
            gated[i*1024:(i+1)*1024] = bytes(1024)
    return bytes(gated)


def first_signal(proc, pcm):
    if not exchange(proc, b"reset").get("reset"):
        raise RuntimeError("EOU reset failed")
    for i in range(0, len(pcm) - 2559, 2560):
        # Ignore EOU text entirely. Round up to the last frame actually consumed.
        if exchange(proc, base64.b64encode(pcm[i:i+2560]))["eou"]:
            return ((i // 32 + 80 + 31) // 32) * 32
    return None


def quiet_points(pcm, scores):
    # Require the command to have started before counting quiet time. Replay the
    # same 300 ms voiced onset and 1 s reset used by the default HA segmenter.
    micro = MicroVad()
    last = voiced = silence = 0
    points = {}
    for i in range(0, len(pcm) - 319, 320):
        prob = micro.Process10ms(pcm[i:i+320]) or 0
        if voiced < 30:
            if prob > .2:
                voiced += 1
                silence = 0
            else:
                silence += 1
                if silence >= 100:
                    voiced = 0
        now = i // 32 + 10
        j = now // 32
        if voiced < 30 or prob >= .2 or (j and scores[j-1] > .1):
            last = now
        for guard in (320, 448):
            if now - last >= guard and guard not in points:
                points[guard] = last + guard
    return points


@torch.no_grad()
def evaluate(files, model, proc, temp, modes):
    import mlx.core as mx
    mx.set_cache_limit(256 * 1024 * 1024)
    engine = Engines(Settings(()))
    vad = torch.jit.load(str(model)).eval()
    totals = Counter()
    results = {f"{mode}/{delay}": Counter() for mode in modes for delay in (0, 320, 448)}
    gains = {key: [] for key in results}
    for path in files:
        with wave.open(str(path)) as wav:
            if wav.getparams()[:3] != (1, 2, 16000):
                raise ValueError("Expected 16 kHz mono PCM16")
            pcm = wav.readframes(wav.getnframes())
        duration = len(pcm) // 32
        ref = words(engine.transcribe(path))
        totals["nonempty" if ref else "blank"] += 1
        scores = scores_for(vad, pcm)
        points = quiet_points(pcm, scores)
        cache = {}
        for mode in modes:
            signal = first_signal(proc, detector_audio(pcm, scores, mode))
            for guard in (0, 320, 448):
                key = f"{mode}/{guard}"
                stop = points.get(guard) if guard else signal
                if signal is None or not stop or stop >= duration:
                    continue
                # An old signal must not authorize a later pause.
                if guard and not stop - guard - 160 <= signal <= stop:
                    continue
                if stop not in cache:
                    cache[stop] = shortened(engine, pcm, stop, temp)
                cut = cache[stop]
                counts = results[key]
                if not ref:
                    counts["new_text_on_blank"] += bool(cut)
                    continue
                gains[key].append(duration - stop)
                counts["earlier"] += 1
                counts["matched"] += cut == ref
                counts["lost_one_or_more"] += len(ref) > len(cut)
                counts["lost_two_or_more"] += len(ref) - len(cut) >= 2
    print(json.dumps(totals))
    for key, counts in results.items():
        times = gains[key] + [0] * (totals["nonempty"] - len(gains[key]))
        print(key, json.dumps(dict(counts, median_ms=median(times) if times else None)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", type=Path)
    parser.add_argument("silero", type=Path)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--modes", nargs="+", choices=["raw", "gate", "speex"], default=["raw", "gate", "speex"])
    args = parser.parse_args()
    files = sorted(args.captures.rglob("*.wav"))[:args.limit]
    if not files:
        parser.error("No WAV files found")
    torch.set_num_threads(1)
    helper = Path(__file__).parent / ".build/release/Probe"
    with tempfile.TemporaryDirectory() as tmp, subprocess.Popen(
        [helper, "160"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:
        if not exchange(proc).get("ready"):
            raise RuntimeError("EOU helper failed to load")
        evaluate(files, args.silero, proc, Path(tmp) / "cut.wav", args.modes)


if __name__ == "__main__":
    main()
