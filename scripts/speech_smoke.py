"""Real HTTP/model smoke test. Keys come from the environment, never arguments."""
import argparse
import io
import json
import os
from pathlib import Path
import ssl
import time
import wave

import httpx
from dotenv import load_dotenv


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--ca", help="Caddy root certificate for HTTPS")
    parser.add_argument("--env-file", default=str(Path("~/.config/house-intent/speech.env").expanduser()))
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--expected", default="Turn on the kitchen light.")
    parser.add_argument("--output", type=Path, default=Path(".runtime/reply.wav"))
    parser.add_argument("--timeout", type=float, default=180)
    args = parser.parse_args()
    load_dotenv(args.env_file)
    key = os.getenv("SPEECH_KEY") or os.environ["SPEECH_API_KEYS"].split(",")[0]
    verify = ssl.create_default_context(cafile=args.ca) if args.ca else True
    headers = {"Authorization": f"Bearer {key}"}
    report = {"url": args.url, "timings_seconds": {}}

    def timed(label, method, path, **kwargs):
        started = time.monotonic()
        response = client.request(method, path, headers=headers, **kwargs)
        response.raise_for_status()
        report["timings_seconds"][label] = round(time.monotonic() - started, 3)
        return response

    def normalized(text):
        return " ".join("".join(c.lower() if c.isalnum() else " " for c in text).split())

    with httpx.Client(base_url=args.url, verify=verify, timeout=args.timeout) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.get("/v1/models").status_code == 401
        assert client.get("/v1/models", headers={"Authorization": "Bearer wrong"}).status_code == 401
        report["models_before"] = timed("discovery", "GET", "/v1/models").json()
        transcript = timed("stt", "POST", "/v1/audio/transcriptions",
                           files={"file": ("command.wav", args.input.read_bytes(), "audio/wav")}).json()["text"]
        assert normalized(transcript) == normalized(args.expected), f"Unexpected recognition: {transcript!r}"
        reply_text = "The kitchen light is on."
        reply = timed("tts", "POST", "/v1/audio/speech", json={"input": reply_text})
        assert reply.headers["content-type"] == "audio/wav"
        assert reply.headers["cache-control"] == "no-store"
        with wave.open(io.BytesIO(reply.content)) as wav:
            assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 24000)
            frames = wav.getnframes()
            assert 0 < frames <= 120 * 24000
            pcm = wav.readframes(frames)
            assert len(pcm) == frames * 2 and any(pcm), "Empty or silent TTS output"
            report["reply_duration_seconds"] = round(frames / 24000, 3)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(reply.content)
        # Recognize generated audio too: proves usable speech, beyond WAV headers.
        import numpy as np
        from scipy.signal import resample_poly
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        samples = np.clip(resample_poly(samples, 2, 3), -32768, 32767).astype("<i2")
        audio = io.BytesIO()
        with wave.open(audio, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(samples.tobytes())
        round_trip = timed("tts_to_stt", "POST", "/v1/audio/transcriptions",
                           files={"file": ("reply.wav", audio.getvalue(), "audio/wav")}).json()["text"]
        assert normalized(round_trip) == normalized(reply_text), f"Unexpected TTS recognition: {round_trip!r}"
        assert client.post("/v1/audio/speech", headers=headers,
                           json={"input": "hello", "voice": "unsupported"}).status_code == 400
        report["models_after"] = timed("discovery_after", "GET", "/v1/models").json()
        assert all(model["loaded"] for model in report["models_after"]["data"])
    report["result"] = "passed"
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
