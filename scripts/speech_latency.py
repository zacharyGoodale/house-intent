"""Summarize speech_timing records from the service's stderr log."""
import fileinput
import json
from statistics import median


def report(records):
    def summarize(name, values):
        if values:
            values.sort()
            # Nearest rank remains within the observed range for small samples.
            p95 = values[(95 * len(values) - 1) // 100]
            print(f"{name} (n={len(values)})  median {median(values):.1f} ms  p95 {p95:.1f} ms")

    for backend in sorted({r["backend"] for r in records}):
        rows = [r for r in records if r["backend"] == backend]
        success = [r for r in rows if r["status"] == "ok"]
        errors = sum(r["status"] == "error" for r in rows)
        cancelled = sum(r["status"] == "cancelled" for r in rows)
        print(f"{backend}  attempts {len(rows)}  errors {errors}  cancelled {cancelled}")
        if backend == "elevenlabs":
            fallbacks = sum(r["fallback"] for r in rows)
            print(f"  fallback attempts {fallbacks}/{len(rows)} ({fallbacks / len(rows):.1%})")
            local = [r["first_audio_ms"] for r in success if r["fallback"]]
            summarize("  first audio with fallback", local)
            success = [r for r in success if not r["fallback"]]
        for field in ("first_audio_ms", "transcription_ms", "speaker_wait_ms", "total_ms"):
            summarize("  " + field, [r[field] for r in success if r.get(field) is not None])


if __name__ == "__main__":
    records = []
    for line in fileinput.input():
        if line.startswith("speech_timing "):
            try:
                records.append(json.loads(line.removeprefix("speech_timing ")))
            except json.JSONDecodeError:
                continue  # A live log may end in an incomplete line.
    report(records)
