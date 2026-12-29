import asyncio
import contextlib
import hmac
import json
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import library
from .advice import from_catalog, judge, suggest
from .budget import DEFAULT_CONTEXT, WONT_FIT, label_for, memory_budget
from .downloads import LOW_DISK, Downloads
from .errors import AppError
from .hardware import disk_usage, gpu_memory_limit, read_hardware, total_memory
from .hub import Hub, is_repo, parse_reference
from .keychain import Keychain
from .library import LM_STUDIO, OWN, model_id
from .store import Store
from .variants import SUPPORT

# The window: packaged app and the Vite dev server.
ALLOWED_ORIGINS = ["tauri://localhost", "http://localhost:1420"]
CATALOG = json.loads((Path(__file__).parent / "data/catalog.json").read_text())
LM_STUDIO_DEFAULT = Path.home() / ".lmstudio/models"


class DownloadRequest(BaseModel):
    repo: str
    file: str | None = None
    confirmed: list[str] = []


class StorageRequest(BaseModel):
    models_dir: str | None = None
    lmstudio_dir: str | None = None
    lmstudio_connected: bool | None = None


class TokenRequest(BaseModel):
    token: str


def create_app(
    token: str, data_dir: Path, *, client: httpx.AsyncClient | None = None, keychain=None, budget: int | None = None,
    lmstudio_dir: Path = LM_STUDIO_DEFAULT, free_space=None,
) -> FastAPI:  # fmt: skip
    if not token:
        raise ValueError("The server needs a key")
    default_models = data_dir / "models"
    default_models.mkdir(parents=True, exist_ok=True)
    store = Store(data_dir / "locai.db")
    keychain = keychain or Keychain()
    client = client or httpx.AsyncClient(headers={"User-Agent": "locai"})
    hub = Hub(client, keychain.get)

    def models_dir() -> Path:
        return Path(store.get("models_dir") or default_models)

    def lmstudio() -> tuple[Path, bool]:
        return Path(store.get("lmstudio_dir") or lmstudio_dir), store.get("lmstudio_connected", True)

    def current_budget() -> int:
        return budget if budget is not None else memory_budget(total_memory(), gpu_memory_limit())

    downloads = Downloads(store, hub, models_dir, free_space)
    catalog = [{**entry, "variants": [(v, from_catalog(v)) for v in entry["variants"]]} for entry in CATALOG]
    peaks = {(v["repo"], v["file"]): v["peak_bytes"] for entry in CATALOG for v in entry["variants"]}
    catalog_ids = set(peaks)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        worker = asyncio.create_task(downloads.run())
        yield
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        await client.aclose()
        store.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    expected = f"Bearer {token}".encode()

    @app.middleware("http")
    async def require_key(request: Request, call_next):
        given = request.headers.get("authorization", "").encode()
        if not hmac.compare_digest(given, expected):
            return JSONResponse({"code": "unauthorized", "message": "Wrong key"}, status_code=401)
        return await call_next(request)

    # Added last, so it is outermost: preflight requests carry no key.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["authorization", "content-type"],
    )

    @app.exception_handler(AppError)
    async def show_error(_: Request, error: AppError):
        return JSONResponse({"code": error.code, "message": error.message, **error.details}, status_code=error.status)

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/api/hardware")
    def hardware() -> dict:
        return read_hardware(models_dir())

    @app.get("/api/engines")
    def engines() -> dict:
        return SUPPORT["versions"]

    # Installed models

    def installed() -> list[dict]:
        folder, connected = lmstudio()
        return library.scan(models_dir(), OWN) + (library.scan(folder, LM_STUDIO) if connected else [])

    @app.get("/api/models")
    def models() -> list[dict]:
        limit = current_budget()
        result = []
        for model in installed():
            variant = model["variant"]
            variant.peak_bytes = peaks.get((model["repo"], variant.file))
            listed = (model["repo"], variant.file) in catalog_ids
            result.append(
                {
                    "id": model["id"],
                    "source": model["source"],
                    "repo": model["repo"],
                    **judge(variant, limit, listed),
                }
            )
        return result

    @app.get("/api/models/deletion")
    def deletion(id: str) -> dict:
        _, files, freed = library.deletion(models_dir(), id)
        return {"freed_bytes": freed, "files": len(files)}

    @app.delete("/api/models")
    def delete_model(id: str) -> dict:
        return {"freed_bytes": library.delete(models_dir(), id)}

    # Discover

    def with_status(shown: dict, repo: str, have: set[str]) -> dict:
        waiting = downloads.find(repo, shown["file"])
        return {
            **shown,
            "repo": repo,
            "installed": any(model_id(source, repo, shown["file"]) in have for source in (OWN, LM_STUDIO)),
            "download_state": waiting["state"] if waiting else None,
        }

    def present(described: dict, have: set[str], limit: int, file: str | None = None) -> dict:
        repo, variants = described["repo"], described["variants"]
        chosen = next((i for i, v in enumerate(variants) if file and v.file == file), None)
        return {
            "title": repo.split("/")[1],
            "author": repo.split("/")[0],
            "kind": variants[0].kind if variants else "image" if described["image"] else "text",
            "note": None,
            "license": described["license"],
            "gated": described["gated"],
            "reason": described["reason"],
            "suggested": chosen if chosen is not None else suggest(variants, limit),
            "variants": [
                with_status(judge(v, limit, (repo, v.file) in catalog_ids), repo, have) for v in variants
            ],
        }

    def installed_ids() -> set[str]:
        return {m["id"] for m in installed()}

    @app.get("/api/discover")
    def discover() -> list[dict]:
        have, limit = installed_ids(), current_budget()
        return [
            {
                **{k: entry[k] for k in ("title", "kind", "note", "license")},
                "author": None,
                "gated": False,
                "reason": None,
                "suggested": suggest([v for _, v in entry["variants"]], limit),
                "variants": [with_status(judge(v, limit, True), raw["repo"], have) for raw, v in entry["variants"]],
            }
            for entry in catalog
        ]

    @app.get("/api/search")
    async def search(q: str, kind: str = "text") -> list[dict]:
        have, limit = await asyncio.to_thread(installed_ids), current_budget()
        looks_like_link = "://" in q or q.strip().startswith(("huggingface.co/", "hf.co/")) or is_repo(q.strip())
        if looks_like_link:
            repo, file = parse_reference(q)
            return [present(await hub.describe(repo), have, limit, file)]
        found = await hub.search(q.strip(), "image" if kind == "image" else "text")
        return [entry for d in found if (entry := present(d, have, limit))["kind"] == kind]

    # Downloads

    @app.get("/api/downloads")
    async def list_downloads() -> list[dict]:
        return downloads.list()

    @app.post("/api/downloads")
    async def add_download(ask: DownloadRequest) -> dict:
        if not is_repo(ask.repo):
            raise AppError("bad_link", "This is not a model name")
        if not models_dir().is_dir():
            raise AppError("bad_folder", "The models folder is not available")
        described = await hub.describe(ask.repo)
        variant = next((v for v in described["variants"] if v.file == ask.file), None)
        if variant is None:
            raise AppError("not_found", described["reason"] or "The repository has no such file", 404)
        if not variant.supported:
            raise AppError("unsupported", variant.reason)
        if downloads.find(ask.repo, ask.file) is None:
            if model_id(OWN, ask.repo, ask.file) in await asyncio.to_thread(installed_ids):
                raise AppError("installed", "This model is already downloaded", 409)
            size = sum(described["sizes"][p] for p in variant.files)
            left = downloads.space_after(size)
            if left < 0:
                raise AppError("no_space", "There is not enough free disk space", 409, missing_bytes=-left)
            need, limit = variant.need(DEFAULT_CONTEXT), current_budget()
            warnings = []
            if label_for(need, limit, False) == WONT_FIT:
                warnings.append({"code": "wont_fit", "need_bytes": need, "budget_bytes": limit})
            if left < LOW_DISK:
                warnings.append({"code": "low_disk", "left_bytes": left})
            if any(w["code"] not in ask.confirmed for w in warnings):
                raise AppError("confirm", "Please confirm the download", 409, warnings=warnings)
        return downloads.add(ask.repo, described["revision"], variant, described["hashes"], described["sizes"])

    @app.post("/api/downloads/{id}/pause")
    async def pause(id: str) -> dict:
        await downloads.pause(id)
        return {}

    @app.post("/api/downloads/{id}/resume")
    async def resume(id: str) -> dict:
        downloads.resume(id)
        return {}

    @app.delete("/api/downloads/{id}")
    async def remove_download(id: str) -> dict:
        await downloads.remove(id)
        return {}

    # Storage and token

    @app.get("/api/storage")
    def storage() -> dict:
        root, (lm_folder, connected) = models_dir(), lmstudio()
        folders, _ = downloads.incomplete()
        disk = disk_usage(root)
        return {
            "models_dir": str(root),
            "models_bytes": library.folder_size(root) - library.folder_size(root / library.PARTIAL_DIR),
            "incomplete_bytes": sum(library.folder_size(f) for f in folders),
            "disk_free_bytes": disk.free,
            "disk_total_bytes": disk.total,
            "lmstudio_dir": str(lm_folder),
            "lmstudio_exists": lm_folder.is_dir(),
            "lmstudio_connected": connected,
        }

    @app.put("/api/storage")
    async def change_storage(ask: StorageRequest) -> dict:
        own = Path(ask.models_dir).expanduser() if ask.models_dir else models_dir()
        lm_folder = Path(ask.lmstudio_dir).expanduser() if ask.lmstudio_dir else lmstudio()[0]
        for path in [p for p, given in ((own, ask.models_dir), (lm_folder, ask.lmstudio_dir)) if given]:
            if not path.is_absolute() or not path.is_dir():
                raise AppError("bad_folder", "There is no such folder")
        a, b = own.resolve(), lm_folder.resolve()
        if a == b or a in b.parents or b in a.parents:
            raise AppError("bad_folder", "The models folder and the LM Studio folder must be separate")
        if ask.models_dir and own != models_dir():
            if downloads.has_unfinished():
                raise AppError("busy", "Finish or cancel the downloads first", 409)
            try:
                probe = own / ".locai-write-test"
                probe.touch()
                probe.unlink()
            except OSError:
                raise AppError("bad_folder", "The app cannot write to this folder") from None
            store.set("models_dir", str(own))
        if ask.lmstudio_dir:
            store.set("lmstudio_dir", str(lm_folder))
        if ask.lmstudio_connected is not None:
            store.set("lmstudio_connected", ask.lmstudio_connected)
        return await asyncio.to_thread(storage)

    @app.post("/api/storage/clean")
    async def clean() -> dict:
        await downloads.clean()
        return await asyncio.to_thread(storage)

    @app.get("/api/token")
    def token_state() -> dict:
        return {"saved": keychain.get() is not None}

    @app.put("/api/token")
    def save_token(ask: TokenRequest) -> dict:
        value = ask.token.strip()
        if not value.startswith("hf_") or not value.isascii() or not value.isprintable() or " " in value:
            raise AppError("bad_token", "A Hugging Face token starts with hf_")
        keychain.set(value)
        hub.forget()
        return {"saved": True}

    @app.delete("/api/token")
    def delete_token() -> dict:
        keychain.clear()
        hub.forget()
        return {"saved": False}

    return app
