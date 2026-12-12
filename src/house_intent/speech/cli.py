"""Run the speech service on loopback; put a TLS proxy in front for LAN clients."""
import argparse
import logging
import os
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

DEFAULT_ENV = Path("~/.config/house-intent/speech.env").expanduser()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=None,
                        help=f"SPEECH_* settings file (default: {DEFAULT_ENV} if it exists)")
    parser.add_argument("--host", default="127.0.0.1", help="bind address; keep loopback behind a TLS proxy")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    env_file = args.env_file or (DEFAULT_ENV if DEFAULT_ENV.exists() else None)
    if env_file is not None:
        if not env_file.is_file():
            parser.error(f"env file not found: {env_file}")
        load_dotenv(env_file, override=False)
    if not os.getenv("SPEECH_API_KEYS"):
        parser.error("set SPEECH_API_KEYS (see deploy/speech/speech.env.example)")
    # Enable only the metadata logger. HTTP client logs may contain voice IDs.
    from .timing import logger
    logger.setLevel(logging.INFO)
    logger.addHandler(logging.StreamHandler())
    logger.propagate = False
    # One worker and small WebSocket frames are part of the speech contract.
    uvicorn.run("house_intent.speech.app:create_app", factory=True, host=args.host,
                port=args.port, workers=1, access_log=False, timeout_keep_alive=5,
                ws="websockets", ws_max_size=8192, ws_max_queue=4,
                ws_per_message_deflate=False)


if __name__ == "__main__":
    main()
