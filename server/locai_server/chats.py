"""Chats and their history. An answer is made on the server, so it goes on whatever the window shows."""

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing

from .budget import DEFAULT_CONTEXT
from .engines import EngineError, Model, Params
from .errors import AppError
from .runner import Runner
from .store import Store

DEFAULTS = {
    "system_prompt": "",
    "temperature": 0.7,
    "top_p": 0.95,
    "max_tokens": None,
    "context_length": DEFAULT_CONTEXT,
}
ACTIVE = ("queued", "loading", "reading", "writing")
_SAVE_SECONDS = 1
_STREAM_PAUSE = 0.03


class _Answer:
    """An answer being made. `changed` wakes everybody who watches it."""

    def __init__(self, message: dict):
        self.message = message
        self.task: asyncio.Task | None = None
        self.changed = asyncio.Event()

    def update(self, **values) -> None:
        self.message.update(values)
        old, self.changed = self.changed, asyncio.Event()
        old.set()


class Chats:
    def __init__(self, store: Store, runner: Runner):
        self._store, self._runner = store, runner
        self._answers: dict[str, _Answer] = {}
        store.stop_unfinished(ACTIVE)

    @property
    def active(self) -> bool:
        return bool(self._answers)

    # History

    def find(self, search: str = "") -> list[dict]:
        return [{**c, "active": c["id"] in self._answers} for c in self._store.chats(search.strip().casefold())]

    def get(self, id: str) -> dict:
        chat = self._store.chat(id)
        if chat is None:
            raise AppError("not_found", "There is no such chat", 404)
        messages = self._store.messages(id)
        if answer := self._answers.get(id):
            messages = [answer.message if m["id"] == answer.message["id"] else m for m in messages]
        return {**chat, "settings": {**DEFAULTS, **chat["settings"]}, "messages": messages}

    def create(self, model_id: str | None, settings: dict) -> dict:
        id = uuid.uuid4().hex
        self._store.save_chat(
            {"id": id, "title": "New chat", "model_id": model_id, "settings": {**DEFAULTS, **settings}}
        )
        return self.get(id)

    def change(self, id: str, title: str | None, model_id: str | None, settings: dict | None) -> dict:
        chat = self.get(id)
        if title is not None:
            chat["title"] = " ".join(title.split())[:200] or chat["title"]
        chat["model_id"] = model_id or chat["model_id"]
        chat["settings"].update(settings or {})
        self._store.save_chat(chat)
        return self.get(id)

    def pin(self, id: str, pinned: bool) -> None:
        self._store.pin_chat(id, pinned)

    async def delete(self, id: str) -> None:
        await self.stop(id)
        self._store.delete_chat(id)

    # Answers

    def answer(self, id: str, model: Model, context: int, text: str | None, replace: str | None) -> dict:
        """Adds a question and starts answering it. `replace` drops that message and all after it first."""
        chat = self.get(id)
        if id in self._answers:
            raise AppError("busy", "This chat is already being answered", 409)
        messages = chat["messages"]
        if replace:
            index = next((i for i, m in enumerate(messages) if m["id"] == replace), None)
            if index is None or (messages[index]["role"] == "user") != (text is not None):
                raise AppError("not_found", "There is no such message", 404)
            messages = messages[:index]
        if text is not None:
            if not text.strip():
                raise AppError("empty", "The message is empty")
            messages.append(self._message("user", content=text, state="done"))
        if not messages or messages[-1]["role"] != "user":
            raise AppError("empty", "There is nothing to answer")
        reply = self._message("assistant", state="queued", model=model.name)
        self._store.replace_messages(id, [*messages, reply])
        if len(messages) == 1 and chat["title"] == "New chat":
            chat["title"] = " ".join(messages[0]["content"].split())[:60]
        self._store.save_chat(chat, touch=True)

        history = [{"role": m["role"], "content": m["content"]} for m in messages if m["content"]]
        if system := chat["settings"]["system_prompt"].strip():
            history.insert(0, {"role": "system", "content": system})
        settings = chat["settings"]
        params = Params(settings["temperature"], settings["top_p"], settings["max_tokens"], context)
        answer = self._answers[id] = _Answer(reply)
        answer.task = asyncio.create_task(self._make(id, answer, model, history, params))
        return self.get(id)

    @staticmethod
    def _message(role: str, **values) -> dict:
        empty = {
            "content": "",
            "thinking": "",
            "model": None,
            "tokens": None,
            "speed": None,
            "end": None,
            "error": None,
        }
        return {"id": uuid.uuid4().hex, "role": role, **empty, **values}

    async def _make(self, id: str, answer: _Answer, model: Model, history: list[dict], params: Params) -> None:
        message = answer.message
        try:
            try:
                await self._run(answer, model, history, params)
            except EngineError as e:
                # A crash loses nothing: start the engine again, and repeat if no text was shown yet.
                if e.code != "crashed":
                    raise
                if message["content"] or message["thinking"]:
                    self._runner.load(model, params.context)
                    raise
                await self._run(answer, model, history, params)
        except asyncio.CancelledError:
            answer.update(state="stopped")
        except EngineError as e:
            answer.update(state="failed", error={"code": e.code, "message": e.message})
        except Exception as e:
            answer.update(state="failed", error={"code": "server", "message": f"Something went wrong: {e}"})
        finally:
            self._finish(id, answer)

    def _finish(self, id: str, answer: _Answer) -> None:
        del self._answers[id]
        self._store.save_message(answer.message)

    async def _run(self, answer: _Answer, model: Model, history: list[dict], params: Params) -> None:
        message = answer.message
        saved = time.monotonic()
        first, pieces = 0.0, 0

        async with self._runner.use(model, params.context, lambda: answer.update(state="loading")) as engine:
            answer.update(state="reading", progress=0)
            async with aclosing(engine.run(history, params)) as events:
                async for event in events:
                    now = time.monotonic()
                    if "progress" in event:
                        answer.update(progress=event["progress"])
                    elif "end" in event:
                        answer.update(
                            state="done", end=event["end"], tokens=event["tokens"], speed=event["tokens_per_second"]
                        )
                    else:
                        field, text = next(iter(event.items()))
                        if not message[field]:
                            text = text.lstrip()
                        # Close to the real count: engines send tokens one by one. Kept if the answer is stopped.
                        pieces += 1
                        first = first or now
                        speed = (pieces - 1) / (now - first) if now > first else None
                        answer.update(state="writing", tokens=pieces, speed=speed, **{field: message[field] + text})
                        if now - saved > _SAVE_SECONDS:
                            saved = now
                            self._store.save_message(message)

    async def stop(self, id: str) -> None:
        if answer := self._answers.get(id):
            answer.task.cancel()
            await asyncio.gather(answer.task, return_exceptions=True)
            if self._answers.get(id) is answer:  # cancelled before its first step
                answer.update(state="stopped")
                self._finish(id, answer)

    async def close(self) -> None:
        for id in tuple(self._answers):
            await self.stop(id)

    async def watch(self, id: str) -> AsyncIterator[str]:
        """JSON lines about the current answer: only the new part of the texts, until it is finished."""
        answer = self._answers.get(id)
        if answer is None:
            return
        shown = {"content": 0, "thinking": 0}
        while True:
            changed = answer.changed
            message = answer.message
            line = {k: v for k, v in message.items() if k not in shown}
            for field, length in shown.items():
                line[field] = message[field][length:]
                shown[field] = len(message[field])
            yield json.dumps(line) + "\n"
            if message["state"] not in ACTIVE:
                return
            await changed.wait()
            await asyncio.sleep(_STREAM_PAUSE)  # several tokens may come together
