"""One metadata-only record per synthesis phrase or transcription worker call."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
from time import perf_counter

logger = logging.getLogger(__name__)


def elapsed_ms(start):
    return round((perf_counter() - start) * 1000, 2)


@contextmanager
def timing(operation, backend):
    fields = {"operation": operation, "backend": backend,
              "ts": datetime.now(timezone.utc).isoformat(), "status": "ok"}
    start = perf_counter()
    try:
        yield start, fields
    except GeneratorExit:
        fields["status"] = "cancelled"
        raise
    except Exception:
        fields["status"] = "error"
        raise
    finally:
        fields["total_ms"] = elapsed_ms(start)
        logger.info("speech_timing %s", json.dumps(fields, separators=(",", ":")))
