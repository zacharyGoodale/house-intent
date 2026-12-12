"""Optional, signal-only endpoint detector. No STT or home actions on this socket."""
import asyncio
import base64
import hashlib
import hmac
import io
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from fastapi import WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

from .timing import logger as timing_log

LOG = logging.getLogger(__name__)
PATH = "/v1/audio/eou"
SILERO_SHA256 = "07b3e9d41c520f59db3ca3f38fb944eb87e641bc3108ba14254f062b3fd9b24a"
FRAME_BYTES = 1024  # 32 ms of mono 16 kHz PCM16


class NoiseGate:
    """Silero sees the original samples. Only FluidAudio sees the muted frames."""

    def __init__(self, path):
        import torch

        model = Path(path).read_bytes()
        if hashlib.sha256(model).hexdigest() != SILERO_SHA256:
            raise ValueError("Unexpected Silero model")
        self.torch = torch
        self.model = torch.jit.load(io.BytesIO(model), map_location="cpu").eval()
        self.reset()
        self.process(bytes(FRAME_BYTES))  # warm up outside the first utterance

    def reset(self):
        self.model.reset_states()
        self.seen = False
        self.quiet = 0

    def process(self, frame):
        with self.torch.no_grad():
            samples = np.frombuffer(frame, "<i2").astype("float32") / 32768
            probability = self.model(self.torch.from_numpy(samples), 16000).item()
        return self.apply(frame, probability)

    def apply(self, frame, probability):
        self.seen |= probability >= .5
        self.quiet = self.quiet + 1 if probability < .1 else 0
        return bytes(FRAME_BYTES) if self.seen and self.quiet > 3 else frame


class Detector:
    def __init__(self, settings):
        self.settings = settings
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="eou-gate")
        self.process = None
        self.available = False
        self.busy = False

    async def start(self):
        try:
            self.gate = await self.cpu(NoiseGate, self.settings.eou_silero)
            self.process = await asyncio.create_subprocess_exec(
                self.settings.eou_helper, "--signal-only", stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                env={k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR") if k in os.environ})
            if await self.exchange(None, 20) != {"ready": True}:
                raise RuntimeError("Invalid startup")
            self.available = True
        except Exception as exc:
            LOG.warning("EOU disabled, using Assist endpoint (%s)", type(exc).__name__)
            await self.close()

    async def cpu(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self.worker, fn, *args)

    async def exchange(self, line, timeout=1):
        async with asyncio.timeout(timeout):
            if line is not None:
                self.process.stdin.write(line + b"\n")
                await self.process.stdin.drain()
            return json.loads(await self.process.stdout.readline())

    async def close(self):
        self.available = False
        if self.process is not None and self.process.returncode is None:
            try:
                self.process.kill()
            except ProcessLookupError:
                pass
            await self.process.wait()
        await asyncio.to_thread(self.worker.shutdown, wait=True)

    async def listen(self, ws):
        await self.cpu(self.gate.reset)
        if await self.exchange(b"reset") != {"reset": True}:
            raise RuntimeError("Invalid EOU reset")
        pending = bytearray()
        for count in range(1, 1876):  # 60 seconds
            message = await asyncio.wait_for(ws.receive(), 5)
            if message["type"] == "websocket.disconnect":
                return
            frame = message.get("bytes")
            if not frame or len(frame) != FRAME_BYTES:
                await ws.close(code=1008)
                return
            pending.extend(await self.cpu(self.gate.process, frame))
            if len(pending) >= 2560:  # 80 ms of gated audio
                answer = await self.exchange(base64.b64encode(pending[:2560]))
                del pending[:2560]
                if type(answer.get("eou")) is not bool:
                    raise RuntimeError("Invalid EOU response")
                if answer["eou"]:
                    await ws.send_json({"stop": True, "frame": count})
                    timing_log.info("eou_signal ts=%s audio_ms=%d", datetime.now(timezone.utc).isoformat(), count * 32)
                    return
            await ws.send_json({"stop": False, "frame": count})

    async def socket(self, ws: WebSocket):
        token = ws.headers.get("authorization", "").encode()
        valid = False
        for key in self.settings.api_keys:
            valid |= hmac.compare_digest(token, ("Bearer " + key).encode())
        if not valid or "origin" in ws.headers or ws.query_params or not self.available or self.busy:
            await ws.close(code=1008)
            return
        self.busy = True
        try:
            await ws.accept()
            await self.listen(ws)
        except (WebSocketDisconnect, OSError):
            pass
        except Exception as exc:
            LOG.warning("EOU stream failed, using Assist endpoint (%s)", type(exc).__name__)
        finally:
            self.busy = False
            if self.process.returncode is not None:
                self.available = False
            if ws.application_state == WebSocketState.CONNECTED:
                try:
                    await ws.close()
                except (OSError, WebSocketDisconnect, RuntimeError):
                    pass
