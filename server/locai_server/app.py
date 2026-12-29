import asyncio
import contextlib
import hmac
import json
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import library
from .advice import from_catalog, judge, suggest
from .budget import DEFAULT_CONTEXT, WONT_FIT, label_for, memory_budget
from .chats import Chats
from .downloads import LOW_DISK, Downloads
from .engines import EngineError, Model, create
from .errors import AppError
from .hardware import disk_usage, gpu_memory_limit, read_hardware, total_memory
from .hub import Hub, is_repo, parse_reference
from .keychain import Keychain
from .library import LM_STUDIO, OWN, model_id
from .runner import IDLE_MINUTES, Runner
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


class ChatSettings(BaseModel):
    system_prompt: str | None = None
    temperature: float | None = Field(None, ge=0, le=2)
    top_p: float | None = Field(None, gt=0, le=1)
    max_tokens: int | None = Field(None, ge=1)  # null: until the context is full
    context_length: int | None = Field(None, ge=512)

    def given(self) -> dict:
        values = self.model_dump(exclude_unset=True)
        return {k: v for k, v in values.items() if v is not None or k == "max_tokens"}


class ChatRequest(BaseModel):
    title: str | None = None
    model_id: str | None = None
    settings: ChatSettings = ChatSettings()


class AnswerRequest(BaseModel):
    text: str | None = None
    replace: str | None = None
    force: bool = False


class LoadRequest(BaseModel):
    model_id: str
    context_length: int = Field(DEFAULT_CONTEXT, ge=512)
    force: bool = False


class PreferencesRequest(BaseModel):
    idle_minutes: int = Field(ge=0, le=24 * 60)


def create_app(
    token: str, data_dir: Path, *, client: httpx.AsyncClient | None = None, keychain=None, budget: int | None = None,
    lmstudio_dir: Path = LM_STUDIO_DEFAULT, free_space=None, make_engine=create,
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

    def idle_minutes() -> int:
        return store.get("idle_minutes", IDLE_MINUTES)

    downloads = Downloads(store, hub, models_dir, free_space)
    runner = Runner(idle_minutes, make_engine)
    chats = Chats(store, runner)
    catalog = [{**entry, "variants": [(v, from_catalog(v)) for v in entry["variants"]]} for entry in CATALOG]
    peaks = {(v["repo"], v["file"]): v["peak_bytes"] for entry in CATALOG for v in entry["variants"]}
    catalog_ids = set(peaks)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        workers = [asyncio.create_task(downloads.run()), asyncio.create_task(runner.watch())]
        yield
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        await chats.close()
        await runner.close()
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

    @app.exception_handler(EngineError)
    async def show_engine_error(_: Request, error: EngineError):
        return JSONResponse({"code": error.code, "message": error.message}, status_code=400)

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
    async def delete_model(id: str) -> dict:
        if runner.model and runner.model.id == id:
            if runner.busy:
                raise AppError("busy", "The model is in use. Stop it first", 409)
            await runner.unload()
        return {"freed_bytes": await asyncio.to_thread(library.delete, models_dir(), id)}

    # The model in memory

    async def prepare(model_id: str | None, context: int, force: bool) -> tuple[Model, int]:
        """Finds the model and makes sure it can be loaded with this context length."""
        if not model_id:
            raise AppError("no_model", "Choose a model first")
        found = next((m for m in await asyncio.to_thread(installed) if m["id"] == model_id), None)
        if found is None:
            raise AppError("not_found", "This model is no longer on the disk. Choose another one", 404)
        variant = found["variant"]
        if variant.kind != "text":
            raise AppError("not_text", "This model makes images. Choose a text model")
        if not variant.supported:
            raise AppError("unsupported", variant.reason)
        context = min(context, variant.context_length or context)
        root = models_dir() if found["source"] == OWN else lmstudio()[0]
        folder = root / found["repo"]
        model = Model(model_id, found["repo"].split("/")[1], variant.format, folder / (variant.file or ""))
        need, limit = variant.need(context), current_budget()
        if need > limit and not force and not runner.has(model_id, context):
            raise AppError("wont_fit", "This model needs too much memory", 409, need_bytes=need, budget_bytes=limit)
        return model, context

    @app.get("/api/engine")
    async def engine() -> dict:
        return runner.status()

    @app.post("/api/engine/load")
    async def load_model(ask: LoadRequest) -> dict:
        model, context = await prepare(ask.model_id, ask.context_length, ask.force)
        if runner.busy:
            raise AppError("busy", "Another model is in use. Wait for it or stop it first", 409)
        runner.load(model, context)
        await asyncio.sleep(0)  # lets it start, so the answer already says "loading"
        return runner.status()

    @app.post("/api/engine/unload")
    async def unload_model() -> dict:
        if chats.active:
            raise AppError("busy", "The model is answering. Stop it first", 409)
        await runner.unload()
        return runner.status()

    @app.get("/api/preferences")
    def preferences() -> dict:
        return {"idle_minutes": idle_minutes()}

    @app.put("/api/preferences")
    def change_preferences(ask: PreferencesRequest) -> dict:
        store.set("idle_minutes", ask.idle_minutes)
        return preferences()

    # Chats

    @app.get("/api/chats")
    async def list_chats(q: str = "") -> list[dict]:
        return chats.find(q)

    @app.post("/api/chats")
    async def create_chat(ask: ChatRequest) -> dict:
        return chats.create(ask.model_id, ask.settings.given())

    @app.get("/api/chats/{id}")
    async def get_chat(id: str) -> dict:
        return chats.get(id)

    @app.put("/api/chats/{id}")
    async def change_chat(id: str, ask: ChatRequest) -> dict:
        return chats.change(id, ask.title, ask.model_id, ask.settings.given())

    @app.delete("/api/chats/{id}")
    async def delete_chat(id: str) -> dict:
        await chats.delete(id)
        return {}

    @app.post("/api/chats/{id}/answer")
    async def answer(id: str, ask: AnswerRequest) -> dict:
        chat = chats.get(id)
        model, context = await prepare(chat["model_id"], chat["settings"]["context_length"], ask.force)
        return chats.answer(id, model, context, ask.text, ask.replace)

    @app.post("/api/chats/{id}/stop")
    async def stop(id: str) -> dict:
        await chats.stop(id)
        return chats.get(id)

    @app.get("/api/chats/{id}/live")
    async def live(id: str) -> StreamingResponse:
        return StreamingResponse(chats.watch(id), media_type="application/x-ndjson")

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
            "variants": [with_status(judge(v, limit, (repo, v.file) in catalog_ids), repo, have) for v in variants],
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
