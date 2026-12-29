"""Hugging Face: search and repository contents. Only reads JSON and the first bytes of GGUF files."""

import asyncio
import json
import re
import time
from collections.abc import Callable
from urllib.parse import quote, unquote, urlsplit

import httpx

from .errors import AppError
from .gguf import HEADER_BYTES, read_metadata
from .library import LORA_HEADER
from .variants import Variant, find_variants, gguf_variants, is_lora, lora_files, lora_variant, why_nothing

ENDPOINT = "https://huggingface.co"
_REPO = re.compile(r"^[A-Za-z0-9][\w.-]{0,95}/[A-Za-z0-9_][\w.-]{0,95}$")
_CACHE_SECONDS = 600
_MANY_LORAS, _LOOK_INSIDE = 60, 8


def parse_reference(text: str) -> tuple[str, str | None]:
    """A link or author/name. Returns the repository and, for a link to a file, its path."""
    text = text.strip()
    path = text
    if "://" in text or text.startswith(("huggingface.co/", "hf.co/")):
        url = urlsplit(text if "://" in text else f"https://{text}")
        if url.hostname not in ("huggingface.co", "www.huggingface.co", "hf.co"):
            raise AppError("bad_link", "This is not a Hugging Face link")
        path = unquote(url.path).strip("/")
    parts = path.split("/")
    repo = "/".join(parts[:2])
    if not is_repo(repo) or (len(parts) > 2 and parts[2] not in ("tree", "blob", "resolve", "discussions")):
        raise AppError("bad_link", "Paste a model link or a name like author/model")
    file = "/".join(parts[4:]) if len(parts) > 4 and parts[2] in ("blob", "resolve") else None
    return repo, file


def is_repo(repo: str) -> bool:
    return bool(_REPO.match(repo)) and ".." not in repo


class Hub:
    def __init__(self, client: httpx.AsyncClient, token: Callable[[], str | None], endpoint: str = ENDPOINT):
        self.client, self._token, self.endpoint = client, token, endpoint
        self._cache: dict[str, tuple[float, dict]] = {}
        self._slots = asyncio.Semaphore(8)

    def headers(self) -> dict:
        token = self._token()
        return {"Authorization": f"Bearer {token}"} if token else {}

    def file_url(self, repo: str, revision: str, path: str) -> str:
        return f"{self.endpoint}/{repo}/resolve/{revision}/{quote(path)}"

    def forget(self) -> None:
        self._cache.clear()

    async def _get(self, url: str, params=None, headers=None) -> httpx.Response:
        try:
            async with self._slots:
                response = await self.client.get(
                    url, params=params, headers={**self.headers(), **(headers or {})}, follow_redirects=True, timeout=20
                )
        except httpx.TransportError as e:
            raise AppError("offline", "No connection to Hugging Face", 503) from e
        raise_for_hub(response.status_code)
        return response

    async def _json(self, path: str, params=None):
        return (await self._get(f"{self.endpoint}/api/models{path}", params)).json()

    async def search(self, query: str, kind: str) -> list[dict]:
        """Descriptions of the most downloaded matches. Repositories that fail to load are left out."""
        common = {"search": query, "sort": "downloads"}
        if kind == "lora":
            asks = [{**common, "filter": "lora", "limit": 20}]
        elif kind == "image":
            asks = [{**common, "filter": "mflux", "limit": 14}, {**common, "pipeline_tag": "text-to-image", "limit": 6}]
        else:
            asks = [{**common, "filter": "gguf", "limit": 12}, {**common, "filter": "mlx", "limit": 12}]
        found = {}
        for page in await asyncio.gather(*(self._json("", ask) for ask in asks)):
            found |= {m["id"]: m.get("downloads", 0) for m in page if is_repo(m["id"])}
        repos = sorted(found, key=found.get, reverse=True)[:20]
        results = await asyncio.gather(*(self.describe(repo) for repo in repos), return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException) and not isinstance(result, AppError):
                raise result
        described = [r for r in results if isinstance(r, dict)]
        if repos and not described:
            raise next(r for r in results if isinstance(r, AppError))
        return described

    async def describe(self, repo: str) -> dict:
        """Name, license, revision, file hashes and the models (`Variant`) inside the repository."""
        saved = self._cache.get(repo)
        if saved and time.monotonic() - saved[0] < _CACHE_SECONDS:
            return saved[1]
        info = await self._json(f"/{repo}")
        revision, entries = info["sha"], []
        url, params = f"{self.endpoint}/api/models/{repo}/tree/{revision}", {"recursive": "1"}
        for _ in range(20):
            page = await self._get(url, params)
            entries += page.json()
            if "next" not in page.links:
                break
            url, params = page.links["next"]["url"], None
            if not url.startswith(f"{self.endpoint}/"):
                break
        files = {e["path"]: e for e in entries if e["type"] == "file"}
        sizes = {path: e["size"] for path, e in files.items()}

        config = meta = None
        if ggufs := gguf_variants(sizes):
            meta = await self._gguf_header(repo, revision, ggufs[0])
        elif 0 < sizes.get("config.json", 0) < 5_000_000:
            try:
                config = json.loads((await self._get(self.file_url(repo, revision, "config.json"))).content)
            except (ValueError, AppError):
                config = None
        card = info.get("cardData") or {}
        bases = card.get("base_model") or []
        names = [n for n in ([bases] if isinstance(bases, str) else bases) if isinstance(n, str)] + [repo]
        variants: list[Variant] = find_variants(
            sizes, names, config if isinstance(config, dict) else None, meta,
            (info.get("gguf") or {}).get("architecture"), info.get("pipeline_tag"),
        )  # fmt: skip
        if not variants and "model_index.json" not in sizes:
            variants = await self._loras(repo, revision, sizes, names[:-1], info.get("tags") or [])
        result = {
            "repo": repo,
            "revision": revision,
            "license": card.get("license") if isinstance(card.get("license"), str) else None,
            "gated": bool(info.get("gated")),
            "downloads": info.get("downloads"),
            "image": info.get("pipeline_tag") in ("text-to-image", "image-to-image"),
            "variants": variants,
            "reason": None if variants else why_nothing(sizes, names),
            "hashes": {p: {"sha256": e["lfs"]["oid"]} if e.get("lfs") else {"git": e["oid"]} for p, e in files.items()},
            "sizes": sizes,
        }
        self._cache[repo] = (time.monotonic(), result)
        return result

    async def _loras(self, repo: str, revision: str, sizes: dict, bases: list[str], tags: list[str]) -> list[Variant]:
        paths = lora_files(sizes)[:_MANY_LORAS]
        if "lora" not in tags and not any(t.startswith("base_model:adapter:") for t in tags):
            # The author does not say what it is, so look inside.
            paths = paths[:_LOOK_INSIDE]
            heads = await asyncio.gather(*(self._head(repo, revision, p, LORA_HEADER) for p in paths))
            paths = [p for p, head in zip(paths, heads, strict=True) if is_lora(head)]
        return [lora_variant(p, sizes[p], bases) for p in paths]

    async def _gguf_header(self, repo: str, revision: str, variant: Variant) -> dict | None:
        try:
            return read_metadata(await self._head(repo, revision, variant.files[0], HEADER_BYTES))
        except ValueError:
            return None

    async def _head(self, repo: str, revision: str, path: str, length: int) -> bytes:
        """The first bytes of a file, or nothing if they cannot be read."""
        url, data = self.file_url(repo, revision, path), b""
        try:
            # Streamed, so a server that ignores Range cannot make us read a whole model.
            async with (
                self._slots,
                self.client.stream(
                    "GET",
                    url,
                    headers={**self.headers(), "Range": f"bytes=0-{length - 1}"},
                    follow_redirects=True,
                    timeout=20,
                ) as response,
            ):
                if response.status_code not in (200, 206):
                    return b""
                async for chunk in response.aiter_bytes():
                    data += chunk
                    if len(data) >= length:
                        break
            return data[:length]
        except httpx.TransportError:
            return b""


def raise_for_hub(status: int) -> None:
    if status in (401, 403):
        raise AppError("needs_access", "This model needs a Hugging Face token, or you must accept its license", 403)
    if status == 404:
        raise AppError("not_found", "Hugging Face has no such model", 404)
    if status == 429:
        raise AppError("busy", "Hugging Face asks to slow down. Try again in a minute", 503)
    if status >= 400:
        raise AppError("hub_error", f"Hugging Face answered with error {status}", 502)
