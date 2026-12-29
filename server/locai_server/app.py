import asyncio
import contextlib
import hmac
import json
import random
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from . import library
from .advice import from_catalog, judge, suggest
from .budget import DEFAULT_CONTEXT, WONT_FIT, label_for, larger_image, memory_budget
from .chats import Chats
from .downloads import LOW_DISK, Downloads
from .engines import EngineError, ImageParams, Model, create
from .errors import AppError
from .hardware import disk_usage, gpu_memory_limit, read_hardware, total_memory
from .hub import Hub, is_repo, parse_reference
from .images import Images
from .keychain import Keychain
from .library import LM_STUDIO, OWN, model_id
from .runner import IDLE_MINUTES, Runner
from .store import Store
from .variants import SUPPORT, Variant

# The window: packaged app and the Vite dev server.
ALLOWED_ORIGINS = ["tauri://localhost", "http://localhost:1420"]
CATALOG = json.loads((Path(__file__).parent / "data/catalog.json").read_text())
LM_STUDIO_DEFAULT = Path.home() / ".lmstudio/models"
PICTURES = Path.home() / "Pictures/locai"
MAX_SEED = 2**32 - 1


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
    pinned: bool | None = None
    model_id: str | None = None
    settings: ChatSettings = ChatSettings()


class AnswerRequest(BaseModel):
    text: str | None = None
    replace: str | None = None
    force: bool = False


class LoraChoice(BaseModel):
    id: str
    strength: float = Field(1, ge=0, le=2)


class ImageRequest(BaseModel):
    model_id: str | None = None
    prompt: str
    negative_prompt: str = ""
    width: int = Field(1024, ge=256, le=2048, multiple_of=16)
    height: int = Field(1024, ge=256, le=2048, multiple_of=16)
    steps: int | None = Field(None, ge=1, le=150)
    guidance: float | None = Field(None, ge=1, le=20)
    seed: int | None = Field(None, ge=0, le=MAX_SEED)
    count: int = Field(1, ge=1, le=10)
    loras: list[LoraChoice] = Field([], max_length=5)
    force: bool = False


class PathRequest(BaseModel):
    path: str


class LoadRequest(BaseModel):
    model_id: str
    context_length: int = Field(DEFAULT_CONTEXT, ge=512)
    force: bool = False


class PreferencesRequest(BaseModel):
    idle_minutes: int = Field(ge=0, le=24 * 60)


def family(base: str | None) -> str | None:
    """Models that one mflux command runs. A LoRA for one of them can suit the others."""
    return SUPPORT["mflux"][base]["module"] if base else None


def image_options(base: str | None) -> dict | None:
    """The settings an image model has. For a LoRA only its family matters."""
    if base is None:
        return None
    options = {k: v for k, v in SUPPORT["mflux"][base].items() if k not in ("repo", "module")}
    return {**options, "family": family(base)}


def create_app(
    token: str, data_dir: Path, *, client: httpx.AsyncClient | None = None, keychain=None, budget: int | None = None,
    lmstudio_dir: Path = LM_STUDIO_DEFAULT, free_space=None, make_engine=create,
    pictures: Path = PICTURES,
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
    images = Images(store, runner, pictures, data_dir / "work")
    catalog = [{**entry, "variants": [(v, from_catalog(v)) for v in entry["variants"]]} for entry in CATALOG]
    peaks = {(v["repo"], v["file"]): v["peak_bytes"] for entry in CATALOG for v in entry["variants"]}
    catalog_ids = set(peaks)
    lora_settings = {(v["repo"], v["file"]): e.get("settings") for e in CATALOG for v in e["variants"]}

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        workers = [asyncio.create_task(downloads.run()), asyncio.create_task(runner.watch())]
        yield
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        await chats.close()
        await images.close()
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
                    "options": image_options(variant.base),
                    "settings": lora_settings.get((model["repo"], variant.file)),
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

    def pick(models: list[dict], model_id: str | None, kind: str) -> tuple[Model, Variant]:
        if not model_id:
            raise AppError("no_model", "Choose a model first")
        found = next((m for m in models if m["id"] == model_id), None)
        if found is None:
            what = "LoRA" if kind == "lora" else "model"
            raise AppError("not_found", f"This {what} is no longer on the disk. Choose another one", 404)
        variant = found["variant"]
        if variant.kind != kind:
            raise AppError(
                "wrong_kind",
                {"text": "Choose a text model", "image": "Choose an image model"}.get(kind, "This is not a LoRA"),
            )
        if not variant.supported:
            raise AppError("unsupported", variant.reason)
        root = models_dir() if found["source"] == OWN else lmstudio()[0]
        path = root / found["repo"] / (variant.file or "")
        model = Model(
            model_id, found["repo"].split("/")[1], variant.format, path, variant.base, (variant.bits or 0) < 16
        )  # fmt: skip
        variant.peak_bytes = peaks.get((found["repo"], variant.file))
        return model, variant

    def check_memory(need: int, force: bool) -> None:
        limit = current_budget()
        if need > limit and not force:
            raise AppError("wont_fit", "This model needs too much memory", 409, need_bytes=need, budget_bytes=limit)

    async def prepare(model_id: str | None, context: int, force: bool) -> tuple[Model, int]:
        """Finds the model and makes sure it can be loaded with this context length."""
        model, variant = pick(await asyncio.to_thread(installed), model_id, "text")
        context = min(context, variant.context_length or context)
        check_memory(variant.need(context), force or runner.has(model.id, context))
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
        if chats.active or images.active:
            raise AppError("busy", "The model is in use. Stop it first", 409)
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
        if ask.pinned is not None:
            chats.pin(id, ask.pinned)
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

    # Images

    @app.get("/api/images")
    async def list_images() -> list[dict]:
        return images.list()

    @app.post("/api/images")
    async def make_images(ask: ImageRequest) -> list[dict]:
        prompt = ask.prompt.strip()
        if not prompt:
            raise AppError("empty", "Write a prompt first")
        have = await asyncio.to_thread(installed)
        model, variant = pick(have, ask.model_id, "image")
        options = SUPPORT["mflux"][model.base]
        loras, extra = [], larger_image(ask.width * ask.height)
        for choice in ask.loras:
            lora, about = pick(have, choice.id, "lora")
            if not options["lora"] or family(about.base) not in (None, options["module"]):
                raise AppError("wrong_lora", f"{lora.name} is made for another model")
            loras.append((lora, choice.strength))
            extra += about.weights_bytes
        check_memory(variant.need(DEFAULT_CONTEXT) + extra, ask.force)

        # A setting that the model does not have must not reach the engine or the history.
        guidance = (ask.guidance or options["default_guidance"]) if options["guidance"] else None
        shared = {
            "negative_prompt": ask.negative_prompt.strip() if options["negative"] and guidance != 1 else "",
            "width": ask.width,
            "height": ask.height,
            "steps": (ask.steps or options["steps"]) if options["steps"] else None,
            "guidance": guidance,
        }
        first = ask.seed if ask.seed is not None else random.randint(0, MAX_SEED)
        made = []
        for number in range(ask.count):
            settings = {**shared, "seed": (first + number) % (MAX_SEED + 1)}
            named = [{"name": lora.name, "strength": strength} for lora, strength in loras]
            about = {"app": "locai", "model": model.name, "prompt": prompt, **settings, "loras": named}
            paths = [{"path": lora.path.as_posix(), "strength": strength} for lora, strength in loras]
            params = ImageParams(**settings, loras=paths, output="", about=about)
            chosen = [{"id": lora.id, "name": lora.name, "strength": strength} for lora, strength in loras]
            made.append(images.add(model, params, prompt, {"model_id": model.id, **settings, "loras": chosen}))
        return made

    @app.delete("/api/images/{id}")
    async def remove_image(id: str) -> dict:
        await images.remove(id)
        return {}

    @app.get("/api/images/{id}/file")
    def image_file(id: str) -> FileResponse:
        return FileResponse(images.file(id), media_type="image/png")

    @app.get("/api/images/{id}/small")
    def small_image(id: str) -> Response:
        return Response(images.small(id), media_type="image/jpeg")

    @app.post("/api/images/{id}/save")
    def save_image(id: str, ask: PathRequest) -> dict:
        images.save_copy(id, Path(ask.path))
        return {}

    @app.post("/api/images/{id}/copy")
    async def copy_image(id: str) -> dict:
        await images.copy(id)
        return {}

    @app.post("/api/loras")
    def add_lora(ask: PathRequest) -> dict:
        return {"id": library.add_lora(models_dir(), Path(ask.path))}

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
        found = await hub.search(q.strip(), kind if kind in ("image", "lora") else "text")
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
