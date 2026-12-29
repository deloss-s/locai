"""Image jobs and their history. Every image waits for its own turn, and its settings are kept with it."""

import asyncio
import io
import re
import shutil
import time
import uuid
from collections.abc import Callable
from contextlib import aclosing
from datetime import datetime
from pathlib import Path

from .engines import EngineError, ImageParams, Model
from .errors import AppError
from .runner import Runner
from .store import Store

ACTIVE = ("queued", "loading", "reading", "drawing", "finishing")
SMALL = 320
NO_MEMORY = "There was not enough memory. Choose a smaller size or a smaller version of the model."
_COPY = "on run argv\nset the clipboard to (read (POSIX file (item 1 of argv)) as «class PNGf»)\nend run"


class Images:
    def __init__(self, store: Store, runner: Runner, folder: Path, work: Path):
        self._store, self._runner, self._folder, self._work = store, runner, folder, work
        shutil.rmtree(work, ignore_errors=True)  # left by a crash
        self._items = {item["id"]: item for item in store.images()}
        self._tasks: dict[str, asyncio.Task] = {}
        for item in self._items.values():
            if item["state"] in ACTIVE:
                self._fail(item, "closed", "The app was closed before this image was ready.")

    @property
    def active(self) -> bool:
        return bool(self._tasks)

    def list(self) -> list[dict]:
        """The newest first."""
        return list(reversed(self._items.values()))

    def _get(self, id: str) -> dict:
        if id not in self._items:
            raise AppError("not_found", "There is no such image", 404)
        return self._items[id]

    def add(self, model: Model, params: ImageParams, prompt: str, settings: dict) -> dict:
        id = uuid.uuid4().hex
        item = {
            "id": id, "created": time.time(), "state": "queued", "model": model.name, "prompt": prompt, **settings,
            "step": 0, "total": params.steps, "seconds_left": None, "seconds": None, "file": None, "error": None,
        }  # fmt: skip
        self._items[id] = item
        self._store.save_image(item)
        self._tasks[id] = asyncio.create_task(self._make(item, model, params, prompt))
        return item

    def _fail(self, item: dict, code: str, message: str) -> None:
        item.update(state="failed", error={"code": code, "message": message}, seconds_left=None)
        self._store.save_image(item)

    async def _make(self, item: dict, model: Model, params: ImageParams, prompt: str) -> None:
        work = self._work / item["id"]
        try:
            work.mkdir(parents=True)
            params.output = str(work / "image.png")
            await self._run(item, model, params, prompt)
        except EngineError as e:
            self._fail(item, e.code, NO_MEMORY if e.code == "out_of_memory" else e.message)
        except Exception as e:
            self._fail(item, "server", f"Something went wrong: {e}")
        finally:
            shutil.rmtree(work, ignore_errors=True)
            self._tasks.pop(item["id"], None)

    async def _run(self, item: dict, model: Model, params: ImageParams, prompt: str) -> None:
        started = first = 0.0

        def begin() -> None:
            nonlocal started
            started = time.monotonic()
            item["state"] = "loading"

        async with self._runner.use(model, 0, begin) as engine:
            async with aclosing(engine.run(prompt, params)) as events:
                async for event in events:
                    now = time.monotonic()
                    if "loaded" in event:
                        item["state"] = "reading"
                    elif "step" in event:
                        step, total = event["step"], event["steps"]
                        item.update(state="drawing", step=step, total=total)
                        if step == 1:
                            first = now  # it also reads the model from the disk, so it says nothing about the rest
                        elif step > 1:
                            item["seconds_left"] = (now - first) / (step - 1) * (total - step)
                    elif "finishing" in event:
                        item.update(state="finishing", seconds_left=None)
        file = self._keep(Path(params.output), item)
        item.update(state="done", file=str(file), seconds=round(time.monotonic() - started, 1), seconds_left=None)
        self._store.save_image(item)

    def _keep(self, source: Path, item: dict) -> Path:
        self._folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.fromtimestamp(item["created"]).strftime("%Y-%m-%d %H.%M.%S")
        words = " ".join(re.findall(r"\w+", item["prompt"])[:6])[:50]
        name, number = f"{stamp} {words}".strip(), 1
        while (target := self._folder / f"{name}{f' {number}' if number > 1 else ''}.png").exists():
            number += 1
        shutil.move(source, target)
        return target

    async def remove(self, id: str) -> None:
        """Cancels an image that is not ready, or deletes a finished one together with its file."""
        item = self._get(id)
        if task := self._tasks.get(id):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self._tasks.pop(id, None)  # cancelled before its first step
        if item["file"]:
            Path(item["file"]).unlink(missing_ok=True)
        self._items.pop(id, None)
        self._store.delete_image(id)

    async def close(self) -> None:
        """Unfinished images stay in the history as failed, so their settings are not lost."""
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # Files

    def file(self, id: str) -> Path:
        item = self._get(id)
        if not item["file"] or not Path(item["file"]).is_file():
            raise AppError("file_gone", "The picture is no longer in its folder", 404)
        return Path(item["file"])

    def small(self, id: str) -> bytes:
        from PIL import Image

        with Image.open(self.file(id)) as image:
            image.thumbnail((SMALL, SMALL))
            data = io.BytesIO()
            image.convert("RGB").save(data, "JPEG", quality=85)
        return data.getvalue()

    def save_copy(self, id: str, target: Path) -> None:
        source = self.file(id)
        if not target.is_absolute() or not target.parent.is_dir():
            raise AppError("bad_folder", "There is no such folder")
        if target.exists() and target.samefile(source):
            return
        try:
            shutil.copyfile(source, target)
        except OSError as e:
            raise AppError("not_saved", f"The picture could not be saved: {e.strerror}") from None

    async def copy(self, id: str, command: Callable = asyncio.create_subprocess_exec) -> None:
        process = await command("/usr/bin/osascript", "-e", _COPY, str(self.file(id)))
        if await process.wait():
            raise AppError("not_copied", "The picture could not be copied")
