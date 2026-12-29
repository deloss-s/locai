import asyncio
import hashlib
import json
import re
import struct
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from locai_server.app import create_app
from locai_server.budget import GIB

KEY = {"Authorization": "Bearer test-key"}
GPU_LIMIT = 19069665280  # MacBook Pro M5 Pro, 24 GB


def gguf(arch="qwen35", weights=5000, **values) -> bytes:
    def text(s):
        return struct.pack("<Q", len(s)) + s.encode()

    meta = {"block_count": 32, "attention.head_count": 16, "attention.head_count_kv": 4, "attention.key_length": 256,
            "attention.value_length": 256, "full_attention_interval": 4, "context_length": 4096, **values}  # fmt: skip
    body = text("general.architecture") + struct.pack("<I", 8) + text(arch)
    for key, value in meta.items():
        body += text(f"{arch}.{key}") + struct.pack("<II", 4, value)
    return b"GGUF" + struct.pack("<IQQ", 3, 0, len(meta) + 1) + body + bytes(i % 251 for i in range(weights))


class FakeHub:
    """Hugging Face in memory. `cut` drops the connection after that many bytes of a response."""

    def __init__(self):
        self.repos, self.info, self.requests = {}, {}, []
        self.offline = self.gated = False
        self.cut = self.corrupt = None
        self.on_file = None

    def add(self, repo, files, **info):
        self.repos[repo] = {k: v if isinstance(v, bytes) else json.dumps(v).encode() for k, v in files.items()}
        self.info[repo] = info

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.offline:
            raise httpx.ConnectError("offline", request=request)
        path = request.url.path
        if request.url.host == "cdn.test":
            assert "authorization" not in request.headers
            return self.file(request, path)
        if path == "/api/models":
            return httpx.Response(200, json=[{"id": r, "downloads": 1} for r in self.repos])
        if match := re.fullmatch(r"/api/models/([^/]+/[^/]+)(/tree/rev1)?", path):
            repo = match[1]
            if repo not in self.repos:
                return httpx.Response(404)
            if not match[2]:
                return httpx.Response(200, json={"id": repo, "sha": "rev1", "gated": self.gated, **self.info[repo]})
            entries = []
            for name, data in self.repos[repo].items():
                entry = {"type": "file", "path": name, "size": len(data)}
                if name.endswith((".gguf", ".safetensors")):
                    entry |= {"oid": "x", "lfs": {"oid": hashlib.sha256(data).hexdigest()}}
                else:
                    entry["oid"] = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
                entries.append(entry)
            return httpx.Response(200, json=entries)
        if self.gated and "authorization" not in request.headers:
            return httpx.Response(401)
        # Like the real one: files come from another host.
        return httpx.Response(302, headers={"location": f"https://cdn.test{path}"})

    def file(self, request, path):
        author, name, _, _, file = path.lstrip("/").split("/", 4)
        data = self.repos[f"{author}/{name}"][file]
        if self.on_file:
            self.on_file(file)
        if self.corrupt == file:
            data = b"!" + data[1:]
        start, end, status, headers = 0, len(data), 200, {}
        if match := re.fullmatch(r"bytes=(\d+)-(\d*)", request.headers.get("range", "")):
            start = int(match[1])
            end = min(len(data), int(match[2]) + 1) if match[2] else len(data)
            status, headers = 206, {"content-range": f"bytes {start}-{end - 1}/{len(data)}"}
        body, cut = data[start:end], self.cut

        async def stream():
            if cut is None or match and match[2]:
                yield body
            else:
                yield body[:cut]
                if cut < len(body):
                    raise httpx.ReadError("dropped", request=request)

        return httpx.Response(status, headers=headers, content=stream())


class FakeKeychain:
    def __init__(self):
        self.token = None

    def get(self):
        return self.token

    def set(self, token):
        self.token = token

    def clear(self):
        self.token = None


class FakeEngine:
    """Answers with the words of `script`. A word can be an exception to raise or a number of seconds to wait."""

    script = ["Hello", " there"]
    loads, seen, running = [], [], 0
    load_seconds = 0

    def __init__(self, model):
        self.model, self.alive, self.context = model, False, 0

    def check(self):
        pass

    def can_use(self, context):
        return context == self.context

    async def load(self, context):
        assert FakeEngine.running == 0, "two models in memory"
        FakeEngine.running += 1
        self.alive, self.context = True, context
        FakeEngine.loads.append((self.model.id, context))
        await asyncio.sleep(self.load_seconds)

    async def run(self, messages, params):
        FakeEngine.seen.append((messages, params))
        image = self.model.format == "mflux"
        try:
            yield {"step": 1, "steps": params.steps} if image else {"progress": 1.0}
            for word in list(self.script):
                if isinstance(word, Exception):
                    FakeEngine.script = ["Again"]
                    self.alive = False
                    raise word
                if not isinstance(word, str):
                    await asyncio.sleep(word)
                elif not image:
                    yield {"content": word}
            if image:
                info = PngInfo()
                info.add_itxt("parameters", json.dumps(params.about, ensure_ascii=False))
                Image.new("RGB", (8, 8)).save(params.output, pnginfo=info)
            yield {"end": "stop", "tokens": 2, "tokens_per_second": 50.0}
        finally:
            if image:  # like the real one: a process per picture
                self.alive = False

    async def unload(self):
        self.alive = False
        FakeEngine.running -= 1


class Harness:
    def __init__(self, tmp_path, monkeypatch):
        monkeypatch.setattr("locai_server.downloads.RETRY_DELAYS", (0.02,))
        self.hub, self.keychain = FakeHub(), FakeKeychain()
        self.data, self.lmstudio = tmp_path / "data", tmp_path / "lmstudio"
        self.lmstudio.mkdir()
        self.models = self.data / "models"
        self.pictures = tmp_path / "pictures"
        self.free = 10**12
        self.http = None
        self._open = None

    def start(self):
        app = create_app(
            "test-key", self.data, client=httpx.AsyncClient(transport=httpx.MockTransport(self.hub.handle)),
            keychain=self.keychain, budget=GPU_LIMIT, lmstudio_dir=self.lmstudio, free_space=lambda _: self.free,
            make_engine=FakeEngine, pictures=self.pictures,
        )  # fmt: skip
        self._open = TestClient(app, headers=KEY)
        self.http = self._open.__enter__()
        return self

    def stop(self):
        if self._open:
            self._open.__exit__(None, None, None)
            self._open = None

    def download(self, repo, file=None, confirmed=()):
        return self.http.post("/api/downloads", json={"repo": repo, "file": file, "confirmed": list(confirmed)})

    def wait(self, check, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            items = self.http.get("/api/downloads").json()
            if items and check(items[-1]):
                return items[-1]
            time.sleep(0.01)
        raise AssertionError(f"Timed out: {items}")

    def wait_state(self, state):
        return self.wait(lambda d: d["state"] == state)


@pytest.fixture
def world(tmp_path, monkeypatch):
    for name, value in {
        "script": ["Hello", " there"],
        "loads": [],
        "seen": [],
        "running": 0,
        "load_seconds": 0,
    }.items():
        monkeypatch.setattr(FakeEngine, name, value)
    harness = Harness(tmp_path, monkeypatch)
    yield harness.start()
    harness.stop()


def big(gib: float) -> int:
    return int(gib * GIB)
