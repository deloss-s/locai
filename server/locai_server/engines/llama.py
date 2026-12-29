"""GGUF models: llama-server on a socket file in a private folder, so nothing listens on the network."""

import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

import httpx

from .base import CONTEXT_FULL, MIN_P, NO_MEMORY, PROMPT_STEP, SERVER_DIR, TOP_K, Engine, EngineError, Process

BINARY = SERVER_DIR / "vendor/llama.cpp/llama-server"


class LlamaEngine(Engine):
    _folder: Path | None = None
    _http: httpx.AsyncClient | None = None
    _context = 0

    def check(self) -> None:
        super().check()
        if not BINARY.exists():
            raise EngineError("no_engine", "llama.cpp is not installed. Run: npm run setup")

    def can_use(self, context: int) -> bool:
        return context == self._context

    async def load(self, context: int) -> None:
        self._folder = Path(tempfile.mkdtemp(prefix="locai-"))
        socket = self._folder / "engine.sock"
        command = [
            str(BINARY), "--model", str(self.model.path), "--host", str(socket), "--ctx-size", str(context),
            "--parallel", "1", "--gpu-layers", "all", "--fit", "off", "--cache-ram", "0", "--batch-size",
            str(PROMPT_STEP), "--offline", "--no-ui", "--no-slots", "--log-colors", "off",
        ]  # fmt: skip
        self.process = await Process.start(sys.executable, "-m", "locai_server.engines.guard", *command)
        self._http = httpx.AsyncClient(
            transport=httpx.AsyncHTTPTransport(uds=str(socket)), base_url="http://engine", timeout=None
        )
        while self.alive:
            try:
                if (await self._http.get("/health", timeout=5)).status_code == 200:
                    self._context = context
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.1)
        raise await self.process.failure()

    async def run(self, messages, params):
        body = {
            "messages": messages, "stream": True, "return_progress": True, "temperature": params.temperature,
            "top_p": params.top_p, "top_k": TOP_K, "min_p": MIN_P, "max_tokens": params.max_tokens or -1,
        }  # fmt: skip
        reason = None
        try:
            async with self._http.stream("POST", "/v1/chat/completions", json=body) as response:
                if response.status_code != 200:
                    raise _problem(json.loads(await response.aread()))
                async for line in response.aiter_lines():
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    chunk = json.loads(line[6:])
                    if "error" in chunk:
                        raise _problem(chunk)
                    if progress := chunk.get("prompt_progress"):
                        yield {"progress": progress["processed"] / max(1, progress["total"])}
                    for choice in chunk.get("choices", []):
                        delta = choice["delta"]
                        if text := delta.get("reasoning_content"):
                            yield {"thinking": text}
                        if text := delta.get("content"):
                            yield {"content": text}
                        reason = choice.get("finish_reason") or reason
                    if timings := chunk.get("timings"):
                        tokens = timings["predicted_n"]
                        used = timings["cache_n"] + timings["prompt_n"] + tokens
                        full = reason == "length" and tokens != params.max_tokens and used >= self._context - 1
                        yield {
                            "end": "context" if full else "length" if reason == "length" else "stop",
                            "tokens": tokens,
                            "tokens_per_second": timings["predicted_per_second"],
                        }
                        return
        except httpx.HTTPError:
            pass
        raise await self.process.failure()

    async def unload(self) -> None:
        if self._http:
            await self._http.aclose()
        await super().unload()
        if self._folder:
            shutil.rmtree(self._folder, ignore_errors=True)


def _problem(answer: dict) -> EngineError:
    error = answer.get("error") or {}
    if error.get("type") == "exceed_context_size_error":
        return EngineError(*CONTEXT_FULL)
    message = str(error.get("message", "Unknown error"))
    if "compute error" in message.lower():  # Metal ran out of memory in the middle of an answer
        return EngineError(*NO_MEMORY)
    return EngineError("engine", message[:300])
