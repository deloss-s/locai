"""MLX models: our own worker process around mlx-lm, driven by JSON lines."""

import asyncio
import json
import sys
from dataclasses import asdict

from .base import Engine, EngineError, Process


class MlxEngine(Engine):
    def can_use(self, context: int) -> bool:
        return True  # the cache grows as needed, the worker only watches the limit

    async def load(self, context: int) -> None:
        self.process = await Process.start(
            sys.executable, "-m", "locai_server.engines.mlx_worker", self.model.path.as_posix()
        )
        await self._read()

    async def _read(self) -> dict:
        line = await self.process.line()
        if not line:
            raise await self.process.failure()
        event = json.loads(line)
        if "error" in event:
            raise EngineError(event["error"], event["message"])
        return event

    async def run(self, messages, params):
        await self._send({"messages": messages, **asdict(params)})
        finished = False
        try:
            while not finished:
                try:
                    event = await self._read()
                except EngineError:
                    finished = True
                    raise
                finished = "end" in event
                yield event
        finally:
            if not finished:
                await self._stop()

    async def _send(self, message: dict) -> None:
        await self.process.send(json.dumps(message).encode() + b"\n")

    async def _stop(self) -> None:
        async def drain():
            while "end" not in await self._read():
                pass

        await self._send({"stop": True})
        try:
            await asyncio.wait_for(drain(), 5)
        except EngineError:
            pass
        except TimeoutError:
            await self.process.stop()
