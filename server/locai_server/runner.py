"""Keeps one model in memory and lets one job at a time use it. Jobs wait in line in the order they came."""

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Callable

from .engines import Engine, EngineError, Model, create

IDLE_MINUTES = 15
_CHECK_SECONDS = 15


class Runner:
    def __init__(self, idle_minutes: Callable[[], int], make: Callable[[Model], Engine] = create):
        self._idle_minutes, self._make = idle_minutes, make
        self._lock = asyncio.Lock()
        self._engine: Engine | None = None
        self._loading: asyncio.Task | None = None
        self._last_used = 0.0
        self.model: Model | None = None
        self.context = 0
        self.state = "none"  # none, loading, ready
        self.error: dict | None = None  # why the last Load failed

    @property
    def busy(self) -> bool:
        return self._lock.locked()

    def status(self) -> dict:
        if self.state == "ready" and not self._engine.alive:
            self._forget()
        return {
            "state": self.state,
            "model_id": self.model.id if self.model else None,
            "context": self.context if self.model else None,
            "busy": self.busy,
            "error": self.error,
        }

    def has(self, model_id: str, context: int) -> bool:
        ready = self.state == "ready" and self._engine.alive and self.model.id == model_id
        return ready and self._engine.can_use(context)

    def _forget(self) -> None:
        self._engine = self.model = None
        self.state, self.context = "none", 0

    async def _drop(self) -> None:
        engine = self._engine
        self._forget()
        if engine:
            await engine.unload()

    async def _ensure(self, model: Model, context: int) -> Engine:
        if self.has(model.id, context):
            self.context = context
            return self._engine
        await self._drop()
        engine = self._make(model)
        engine.check()
        self._engine, self.model, self.context, self.state, self.error = engine, model, context, "loading", None
        try:
            await engine.load(context)
        except BaseException:  # cancelled too: Stop during loading frees the memory
            await self._drop()
            raise
        self.state = "ready"
        return engine

    @contextlib.asynccontextmanager
    async def use(
        self, model: Model, context: int, started: Callable[[], None] = lambda: None
    ) -> AsyncIterator[Engine]:
        """`started` is called when the line has moved and the model begins to load."""
        async with self._lock:
            started()
            engine = await self._ensure(model, context)
            try:
                yield engine
            finally:
                self._last_used = time.monotonic()
                if not engine.alive:
                    await self._drop()

    def load(self, model: Model, context: int) -> None:
        async def work():
            try:
                async with self.use(model, context):
                    pass
            except EngineError as e:
                self.error = {"code": e.code, "message": e.message, "model_id": model.id}

        self.error = None
        # Shown at once, before the task gets its turn.
        self._loading = asyncio.create_task(work())

    async def unload(self) -> None:
        """Also cancels a model that is still loading for the Load button."""
        if self._loading and not self._loading.done():
            self._loading.cancel()
            await asyncio.gather(self._loading, return_exceptions=True)
        async with self._lock:
            await self._drop()

    async def watch(self) -> None:
        """Unloads the model when nobody has used it for a while."""
        while True:
            await asyncio.sleep(_CHECK_SECONDS)
            await self.unload_if_idle()

    async def unload_if_idle(self) -> None:
        minutes = self._idle_minutes()
        if minutes and self.state == "ready" and not self.busy:
            if time.monotonic() - self._last_used >= minutes * 60:
                await self.unload()

    async def close(self) -> None:
        if self._loading:
            self._loading.cancel()
            await asyncio.gather(self._loading, return_exceptions=True)
        await self._drop()
