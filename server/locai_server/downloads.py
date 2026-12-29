"""Download queue. One model at a time; survives network loss, pause and restart; every file is checked."""

import asyncio
import hashlib
import json
import logging
import os
import shutil
import time
import uuid
from collections import deque
from pathlib import Path

import httpx

from .errors import AppError
from .hub import Hub, raise_for_hub
from .library import PARTIAL_DIR
from .store import Store
from .variants import MARKER, Variant, safe_path

QUEUED, RUNNING, VERIFYING = "queued", "downloading", "verifying"
PAUSED, FAILED, DONE = "paused", "failed", "completed"
ACTIVE = (QUEUED, RUNNING, VERIFYING)
LOW_DISK = 10_000_000_000
RETRY_DELAYS = (1, 2, 5, 10, 30)
_LAST = ("config.json", "mflux_model.json", MARKER)  # moved last, so a half-moved model is not listed as whole

log = logging.getLogger(__name__)


class _Retry(Exception):
    pass


def file_matches(path: Path, hashes: dict) -> bool:
    with path.open("rb") as f:
        if "sha256" in hashes:
            return hashlib.file_digest(f, "sha256").hexdigest() == hashes["sha256"]
        # Small files are plain git objects: SHA-1 of a header and the contents.
        data = f.read()
        return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() == hashes["git"]


class Downloads:
    def __init__(self, store: Store, hub: Hub, models_dir, free_space=None):
        self.store, self.hub, self._models_dir = store, hub, models_dir
        self._free = free_space or (lambda path: shutil.disk_usage(path).free)
        self._items: dict[str, dict] = {d["id"]: d for d in store.downloads()}
        self._task: asyncio.Task | None = None
        self._current: str | None = None
        self._wake = asyncio.Event()
        self._samples: deque = deque(maxlen=20)
        self._waiting = False
        for item in self._items.values():
            if item["state"] in (RUNNING, VERIFYING):  # the app stopped in the middle
                self._set(item, QUEUED)

    @property
    def root(self) -> Path:
        return self._models_dir()

    # Queue

    def _set(self, item: dict, state: str, error: AppError | None = None) -> None:
        item["state"] = state
        item["error"] = {"code": error.code, "message": error.message} if error else None
        self.store.save_download(item)

    def _partial(self, item: dict) -> Path:
        return self.root / PARTIAL_DIR / item["id"]

    def _have(self, item: dict) -> int:
        if item["state"] == DONE or item.get("moving"):
            return item["total"]
        folder, have = self._partial(item), 0
        for file in item["files"]:
            try:
                have += min((folder / file["path"]).stat().st_size, file["size"])
            except OSError:
                pass
        return have

    def find(self, repo: str, file: str | None) -> dict | None:
        return next(
            (d for d in self._items.values() if d["repo"] == repo and d["file"] == file and d["state"] != DONE), None
        )

    def has_unfinished(self) -> bool:
        return any(d["state"] != DONE for d in self._items.values())

    def space_after(self, extra: int) -> int:
        """Free bytes left once this download and everything already queued is on disk."""
        queued = sum(d["total"] - self._have(d) for d in self._items.values() if d["state"] in ACTIVE)
        return self._free(self.root) - queued - extra

    def add(self, repo: str, revision: str, variant: Variant, hashes: dict, sizes: dict) -> dict:
        if existing := self.find(repo, variant.file):
            if existing["state"] in (PAUSED, FAILED):
                self.resume(existing["id"])
            return self.view(existing)
        if not all(safe_path(p) for p in variant.files):
            raise AppError("bad_files", "The repository has unsafe file names")
        for old in [d for d in self._items.values() if d["repo"] == repo and d["file"] == variant.file]:
            self._forget(old)
        item = {
            "id": uuid.uuid4().hex,
            "state": QUEUED,
            "error": None,
            "repo": repo,
            "revision": revision,
            "file": variant.file,
            "kind": variant.kind,
            "format": variant.format,
            "quant": variant.quant,
            "base": variant.base,
            "total": sum(sizes[p] for p in variant.files),
            "files": [{"path": p, "size": sizes[p], "hashes": hashes[p]} for p in variant.files],
        }
        self._items[item["id"]] = item
        self.store.save_download(item)
        self._wake.set()
        return self.view(item)

    def _get(self, id: str) -> dict:
        if id not in self._items:
            raise AppError("not_found", "There is no such download", 404)
        return self._items[id]

    async def _interrupt(self, item: dict) -> None:
        if self._current == item["id"] and self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def pause(self, id: str) -> None:
        item = self._get(id)
        if item["state"] in ACTIVE:
            self._set(item, PAUSED)
            await self._interrupt(item)

    def resume(self, id: str) -> None:
        item = self._get(id)
        if item["state"] in (PAUSED, FAILED):
            self._set(item, QUEUED)
            self._wake.set()

    async def remove(self, id: str) -> None:
        """Cancels an unfinished download and deletes its files, or hides a finished one."""
        item = self._get(id)
        if item["state"] != DONE:
            self._set(item, PAUSED)
            await self._interrupt(item)
            if item["state"] != DONE:
                await asyncio.to_thread(shutil.rmtree, self._partial(item), True)
        self._forget(item)

    def _forget(self, item: dict) -> None:
        self._items.pop(item["id"], None)
        self.store.remove_download(item["id"])

    def incomplete(self) -> tuple[list[Path], list[dict]]:
        """What Clean up removes: folders of paused and failed downloads, and folders nobody owns."""
        keep = {d["id"] for d in self._items.values() if d["state"] in ACTIVE}
        folder = self.root / PARTIAL_DIR
        folders = [p for p in folder.iterdir() if p.is_dir() and p.name not in keep] if folder.is_dir() else []
        return folders, [d for d in self._items.values() if d["state"] in (PAUSED, FAILED)]

    async def clean(self) -> None:
        folders, items = self.incomplete()
        for item in items:
            self._forget(item)
        for path in folders:
            await asyncio.to_thread(shutil.rmtree, path, True)

    # What the window sees

    def view(self, item: dict) -> dict:
        have, speed = self._have(item), 0
        if self._current == item["id"] and len(self._samples) > 1:
            (t0, b0), (t1, b1) = self._samples[0], self._samples[-1]
            if t1 > t0 and time.monotonic() - t1 < 5:
                speed = int((b1 - b0) / (t1 - t0))
        shown = {k: item[k] for k in ("id", "state", "error", "repo", "file", "kind", "format", "quant", "total")}
        return {
            **shown,
            "done": have,
            "speed": speed,
            "seconds_left": int((item["total"] - have) / speed) if speed else None,
            "waiting_for_network": self._current == item["id"] and self._waiting,
        }

    def list(self) -> list[dict]:
        return [self.view(d) for d in self._items.values()]

    # Work

    async def run(self) -> None:
        while True:
            item = next((d for d in self._items.values() if d["state"] == QUEUED), None)
            if item is None:
                self._wake.clear()
                await self._wake.wait()
                continue
            self._current, self._waiting = item["id"], False
            self._samples.clear()
            self._task = asyncio.create_task(self._work(item))
            try:
                await asyncio.wait({self._task})
            except asyncio.CancelledError:  # the server is stopping: the state stays, so it goes on next time
                self._task.cancel()
                await asyncio.gather(self._task, return_exceptions=True)
                raise
            finally:
                self._current = None
            if not self._task.cancelled() and (error := self._task.exception()):
                if not isinstance(error, AppError):
                    log.error("Download failed", exc_info=error)
                    error = AppError("failed", f"The download stopped: {error}")
                self._set(item, FAILED, error)

    async def _work(self, item: dict) -> None:
        if item.get("moving"):  # stopped between checking and the last move
            self._finish(item)
            return
        if not self.root.is_dir():
            raise AppError("bad_folder", "The models folder is not available")
        self._set(item, RUNNING)
        folder = self._partial(item)
        for file in item["files"]:
            path = folder / file["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            for attempt in (1, 2):
                await self._fetch(item, file, path)
                if file.get("checked"):
                    break
                self._set(item, VERIFYING)
                if await asyncio.to_thread(file_matches, path, file["hashes"]):
                    file["checked"] = True
                    self._set(item, RUNNING)
                    break
                path.unlink()
                if attempt == 2:
                    raise AppError("checksum", f"{file['path']} arrived damaged twice. Try again later")
                self._set(item, RUNNING)
        self._finish(item)

    async def _fetch(self, item: dict, file: dict, path: Path) -> None:
        failures = 0
        while True:
            have = path.stat().st_size if path.exists() else 0
            if have > file["size"]:
                path.unlink()
                have = 0
            if have == file["size"] and path.exists():
                return
            if have == 0:
                file.pop("checked", None)
            if file["size"] - have > self._free(self.root):
                raise AppError("no_space", "There is not enough free disk space")
            try:
                await self._stream(item, file, path, have)
                self._waiting = False
            except (httpx.TransportError, _Retry):
                grown = path.exists() and path.stat().st_size > have
                failures = 1 if grown else failures + 1
                self._waiting = True
                self._samples.clear()
                await asyncio.sleep(RETRY_DELAYS[min(failures, len(RETRY_DELAYS)) - 1])

    async def _stream(self, item: dict, file: dict, path: Path, have: int) -> None:
        if file["size"] == 0:
            path.touch()
            return
        url = self.hub.file_url(item["repo"], item["revision"], file["path"])
        headers = {**self.hub.headers(), "Accept-Encoding": "identity"}
        if have:
            headers["Range"] = f"bytes={have}-"
        # httpx drops the Hugging Face token when the file is served from another host.
        async with self.hub.client.stream(
            "GET", url, headers=headers, follow_redirects=True, timeout=httpx.Timeout(30, connect=15)
        ) as response:
            status = response.status_code
            if status == 416:
                path.unlink(missing_ok=True)
                raise _Retry
            if status == 429 or status >= 500:
                raise _Retry
            raise_for_hub(status)
            resumed = status == 206 and response.headers.get("content-range", "").startswith(f"bytes {have}-")
            if have and status == 206 and not resumed:
                raise _Retry
            total = self._have(item) if resumed or not have else self._have(item) - have
            with path.open("ab" if resumed else "wb") as f:
                left = file["size"] - (have if resumed else 0)
                async for chunk in response.aiter_raw():  # no size: a dropped connection loses nothing
                    self._waiting = False
                    if len(chunk) > left:
                        raise AppError("wrong_size", f"{file['path']} is larger than Hugging Face said")
                    f.write(chunk)
                    left -= len(chunk)
                    total += len(chunk)
                    if not self._samples or time.monotonic() - self._samples[-1][0] > 0.25:
                        self._samples.append((time.monotonic(), total))
                f.flush()
                os.fsync(f.fileno())
            if left:
                raise _Retry  # the server hung up early

    def _finish(self, item: dict) -> None:
        folder, target = self._partial(item), self.root / item["repo"]
        item["moving"] = True
        self._set(item, VERIFYING)
        for file in sorted(item["files"], key=lambda f: f["path"] in _LAST):
            source, destination = folder / file["path"], target / file["path"]
            destination.parent.mkdir(parents=True, exist_ok=True)
            if source.exists() or not destination.exists():
                os.replace(source, destination)
        marker = {"repo": item["repo"], "revision": item["revision"], "base": item["base"]}
        (target / MARKER).write_text(json.dumps(marker) + "\n")
        shutil.rmtree(folder, ignore_errors=True)
        self._set(item, DONE)

