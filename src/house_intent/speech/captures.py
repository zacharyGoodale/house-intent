"""Opt-in local command collection. Samples require a human speaker label."""
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import tempfile
from uuid import uuid4


class AudioCapture:
    def __init__(self, directory, max_files):
        self.directory = Path(directory)
        self.max_files = max_files
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.directory.stat().st_mode & 0o077:
            raise ValueError('Capture directory must be owner-only (mode 0700)')

    def save(self, audio, text, suggested_speaker_id, duration_seconds):
        # The single speech worker serializes capture, including this limit check.
        count = sum(p.is_dir() and p.name.startswith('capture-')
                    for p in self.directory.iterdir())
        if count >= self.max_files:
            logging.getLogger(__name__).warning('Audio capture limit reached; sample skipped')
            return
        now = datetime.now(timezone.utc)
        name = f'capture-{now:%Y%m%dT%H%M%S%fZ}-{uuid4().hex}'
        metadata = {'captured_at': now.isoformat(), 'duration_seconds': duration_seconds,
                    'text': text, 'speaker_id': None,
                    'suggested_speaker_id': suggested_speaker_id}
        # Publish the WAV and review metadata together; clean up on failed writes.
        with tempfile.TemporaryDirectory(prefix='.capture-', dir=self.directory) as temporary:
            staging = Path(temporary)
            for filename, data in [('audio.wav', audio),
                                   ('metadata.json', (json.dumps(metadata, indent=2) + '\n').encode())]:
                path = staging / filename
                path.write_bytes(data)
                path.chmod(0o600)
            staging.rename(self.directory / name)
