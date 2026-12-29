"""Image models. mflux frees the text encoder while it draws, so one process makes one image and then ends."""

import json
import sys
from dataclasses import asdict

from ..variants import SUPPORT
from .base import Engine, EngineError, Process


class MfluxEngine(Engine):
    def can_use(self, context: int) -> bool:
        return False

    async def load(self, context: int) -> None:
        self.process = await Process.start(sys.executable, "-m", "locai_server.engines.mflux_worker")

    async def run(self, prompt, params):
        model = self.model
        job = {
            "model": model.path.as_posix(),
            "base": model.base,
            "module": SUPPORT["mflux"][model.base]["module"],
            "compressed": model.compressed,
            "prompt": prompt,
            **asdict(params),
        }
        try:
            await self.process.send(json.dumps(job).encode() + b"\n")
            while True:
                line = await self.process.line()
                if not line:
                    raise await self.process.failure()
                event = json.loads(line)
                if "error" in event:
                    raise EngineError(event["error"], event["message"])
                yield event
                if "end" in event:
                    return
        finally:
            await self.process.stop()
