"""What every engine can do: check, load, run, stop (close the run), unload."""

import asyncio
import contextlib
import os
import re
import signal
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

SERVER_DIR = Path(__file__).parents[2]
TOP_K, MIN_P = 40, 0.05
# Prompts are read in small steps, so Stop does not wait for a long one.
PROMPT_STEP = 512
_NO_MEMORY = re.compile(
    r"insufficient memory|out of memory|OutOfMemory|failed to allocate|unable to allocate|attempting to allocate", re.I
)


class EngineError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


NO_MEMORY = ("out_of_memory", "There was not enough memory. Choose a smaller version or a shorter context length.")
CONTEXT_FULL = (
    "context_full",
    "This chat no longer fits in the context. Raise Context length or start a new chat.",
)


@dataclass
class Model:
    id: str
    name: str
    format: str
    path: Path  # a GGUF file, or the folder of an MLX or mflux model
    base: str | None = None  # image models: mflux name
    compressed: bool = True


@dataclass
class Params:
    temperature: float
    top_p: float
    max_tokens: int | None  # None: until the context is full
    context: int


@dataclass
class ImageParams:
    negative_prompt: str
    width: int
    height: int
    steps: int | None  # None: the engine's own default
    guidance: float | None
    seed: int
    loras: list[dict]  # path and strength
    output: str
    about: dict  # saved inside the picture


class Process:
    """A child in its own group. It ends when our side of its stdin closes, even if we crash."""

    def __init__(self, child: asyncio.subprocess.Process):
        self._child = child
        self._log: deque[str] = deque(maxlen=60)
        self._reader = asyncio.create_task(self._read_log())

    @classmethod
    async def start(cls, *command: str) -> "Process":
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HF_", "LLAMA_", "LOCAI_", "MFLUX_"))}
        env |= {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PYTHONUNBUFFERED": "1"}
        pipe = asyncio.subprocess.PIPE
        child = await asyncio.create_subprocess_exec(
            *command, stdin=pipe, stdout=pipe, stderr=pipe, cwd=SERVER_DIR, env=env, start_new_session=True, limit=2**24
        )
        return cls(child)

    async def _read_log(self) -> None:
        while True:
            try:
                line = await self._child.stderr.readline()
            except ValueError:  # an endless line
                continue
            if not line:
                return
            self._log.append(line.decode(errors="replace").rstrip())

    @property
    def alive(self) -> bool:
        return self._child.returncode is None

    async def send(self, data: bytes) -> None:
        with contextlib.suppress(ConnectionError):  # the next read reports the crash
            self._child.stdin.write(data)
            await self._child.stdin.drain()

    async def line(self) -> bytes:
        return await self._child.stdout.readline()

    async def failure(self) -> EngineError:
        """Why the process ended."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(asyncio.gather(self._child.wait(), self._reader), 2)
        log = "\n".join(self._log)
        killed = self._child.returncode in (-signal.SIGKILL, 128 + signal.SIGKILL)  # macOS does it to free memory
        if killed or _NO_MEMORY.search(log):
            return EngineError(*NO_MEMORY)
        # Indented lines are pieces of source code from Python warnings.
        last = next((line for line in reversed(self._log) if line and not line[0].isspace()), "")
        return EngineError("crashed", f"The engine stopped unexpectedly. {last[-300:]}".strip())

    async def stop(self) -> None:
        """Returns once the process is gone, so its memory is free."""
        if self.alive:
            self._child.stdin.close()
            try:
                await asyncio.wait_for(self._child.wait(), 3)
            except TimeoutError:
                pass
            finally:
                if self.alive:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(self._child.pid, signal.SIGKILL)
                    await self._child.wait()
        self._reader.cancel()


class Engine(ABC):
    """`run` yields dicts and closing it early stops the engine.
    Text: {"progress": share}, {"content": text}, {"thinking": text}, and at the end
    {"end": stop|length|context, "tokens": n, "tokens_per_second": x}.
    Images: {"loaded": true}, {"step": n, "steps": n}, {"finishing": true}, and {"end": "stop"} once the file is there."""

    def __init__(self, model: Model):
        self.model = model
        self.process: Process | None = None

    @property
    def alive(self) -> bool:
        return self.process is not None and self.process.alive

    def check(self) -> None:
        if not self.model.path.exists():
            raise EngineError("not_found", "The model files are gone")

    @abstractmethod
    async def load(self, context: int) -> None: ...

    @abstractmethod
    def can_use(self, context: int) -> bool:
        """Whether the loaded model can work with this context length without a reload."""

    @abstractmethod
    def run(self, task: list[dict] | str, params: Params | ImageParams) -> AsyncIterator[dict]: ...

    async def unload(self) -> None:
        if self.process:
            await self.process.stop()
