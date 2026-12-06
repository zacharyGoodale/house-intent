"""Optional CPU speaker matching and local enrollment. Profiles contain no audio."""
import argparse
import json
import os
from pathlib import Path
import re
import tempfile
import wave

import numpy as np

MODEL_DIM = 256
MIN_SPEECH_SECONDS = 1.0


def load_profiles(path):
    with np.load(path, allow_pickle=False) as data:
        names = data["names"].tolist()
        vectors = np.asarray(data["embeddings"], dtype=np.float32)
    if (not isinstance(names, list) or not names or
            any(not isinstance(n, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", n) for n in names) or
            len(set(names)) != len(names) or vectors.shape != (len(names), MODEL_DIM) or
            not np.isfinite(vectors).all()):
        raise ValueError("Invalid speaker profiles")
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    if np.any(norms < 1e-6):
        raise ValueError("Empty speaker embedding")
    return names, vectors / norms


def read_speech(path):
    """Use the same PCM WAV format as STT, then trim silence for matching."""
    from resemblyzer import preprocess_wav

    with wave.open(str(path), "rb") as wav:
        count = wav.getnframes()
        if ((wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype())
                != (1, 2, 16000, "NONE") or not 0 < count <= 60 * 16000):
            raise ValueError("Expected 1–60 seconds of PCM16 mono 16000 Hz WAV")
        raw = wav.readframes(count)
        if len(raw) != count * 2:
            raise ValueError("Truncated WAV")
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768
    if not np.any(samples):
        return np.empty(0, dtype=np.float32)
    speech = preprocess_wav(samples)
    if not np.isfinite(speech).all():
        raise ValueError("Invalid audio samples")
    return speech


class SpeakerIdentifier:
    def __init__(self, profiles=None, threshold=0.70, margin=0.10):
        if not 0 <= threshold <= 1 or not 0 <= margin <= 1:
            raise ValueError("Speaker threshold and margin must be between 0 and 1")
        self.names, self.vectors = load_profiles(profiles) if profiles else ([], np.empty((0, MODEL_DIM)))
        self.threshold, self.margin = threshold, margin
        self.encoder = None

    @property
    def loaded(self):
        return self.encoder is not None

    def warmup(self):
        if self.encoder is None:
            import torch
            from resemblyzer import VoiceEncoder
            torch.set_num_threads(2)
            self.encoder = VoiceEncoder(device="cpu", verbose=False)
            # Compile feature extraction and warm the model before admitting requests.
            self.encoder.embed_utterance(np.zeros(16000, dtype=np.float32))

    def embed(self, speech):
        self.warmup()
        embedding = self.encoder.embed_utterance(speech)
        if (embedding.shape != (MODEL_DIM,) or not np.isfinite(embedding).all() or
                np.linalg.norm(embedding) < 1e-6):
            raise ValueError("Invalid speaker embedding")
        return embedding / np.linalg.norm(embedding)

    def match(self, embedding):
        scores = self.vectors @ embedding
        order = np.argsort(scores)[::-1]
        best = int(order[0])
        # Similarity is not a probability. Both gates need real-recording calibration.
        gap = float(scores[best] - scores[order[1]]) if len(order) > 1 else None
        known = scores[best] >= self.threshold and (gap is None or gap >= self.margin)
        return {"speaker_id": self.names[best] if known else None,
                "similarities": dict(zip(self.names, map(float, scores)))}

    def inspect(self, path):
        if not self.names:
            return {"speaker_id": None, "similarities": {}}
        speech = read_speech(path)
        if len(speech) < MIN_SPEECH_SECONDS * 16000:
            return {"speaker_id": None, "similarities": {}}
        return self.match(self.embed(speech))

    def identify(self, path):
        return self.inspect(path)["speaker_id"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profiles", required=True, type=Path)
    parser.add_argument("--enroll", help="Add or replace this speaker ID (lowercase letters, digits, _ or -)")
    parser.add_argument("--threshold", type=float, default=0.70)
    parser.add_argument("--margin", type=float, default=0.10)
    parser.add_argument("audio", nargs="+", type=Path, help="PCM16 mono 16 kHz WAV files")
    args = parser.parse_args()
    if args.enroll and (not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", args.enroll) or len(args.audio) < 2):
        parser.error("Enrollment requires a valid speaker ID and at least two separate recordings")
    if not args.enroll and not args.profiles.exists():
        parser.error("No enrolled speaker profiles exist")
    matcher = SpeakerIdentifier(args.profiles if args.profiles.exists() else None,
                                args.threshold, args.margin)
    if not args.enroll:
        for path in args.audio:
            print(json.dumps({"file": path.name, **matcher.inspect(path)}))
        return
    embeddings = []
    total_samples = 0
    for path in args.audio:
        speech = read_speech(path)
        if len(speech) < MIN_SPEECH_SECONDS * 16000:
            parser.error(f"{path.name}: enrollment needs at least one second of voiced speech per file")
        total_samples += len(speech)
        embeddings.append(matcher.embed(speech))
    if total_samples < 10 * 16000:
        parser.error("Enrollment needs at least ten seconds of voiced speech across all files")
    vector = np.mean(embeddings, axis=0)
    norm = np.linalg.norm(vector)
    if norm < 1e-6:
        parser.error("Enrollment produced an empty voice profile")
    vector /= norm
    profiles = dict(zip(matcher.names, matcher.vectors))
    profiles[args.enroll] = vector
    args.profiles.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Atomic replacement: an interrupted enrollment cannot corrupt existing profiles.
    with tempfile.NamedTemporaryFile(dir=args.profiles.parent, suffix=".npz", delete=False) as f:
        temporary = Path(f.name)
        try:
            np.savez(f, names=list(profiles), embeddings=np.stack(list(profiles.values())))
            f.flush()
            os.replace(temporary, args.profiles)
        finally:
            temporary.unlink(missing_ok=True)
    print(json.dumps({"enrolled": args.enroll, "profile_count": len(profiles)}))


if __name__ == "__main__":
    main()
