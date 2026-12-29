import json
import os
import subprocess
import sys
import time

import pytest
from conftest import FakeEngine, gguf

from locai_server.engines import EngineError
from locai_server.runner import Runner

A, B = "locai:me/a#a.gguf", "locai:me/b#b.gguf"


@pytest.fixture
def chat(world):
    for name in "ab":
        folder = world.models / "me" / name
        folder.mkdir(parents=True)
        (folder / f"{name}.gguf").write_bytes(gguf(context_length=16384))
    return Chat(world.http)


class Chat:
    def __init__(self, http, model=A, **settings):
        self.http = http
        self.id = http.post("/api/chats", json={"model_id": model, "settings": settings}).json()["id"]

    def post(self, path, **body):
        return self.http.post(f"/api/chats/{self.id}/{path}", json=body)

    def get(self):
        return self.http.get(f"/api/chats/{self.id}").json()

    def lines(self):
        return [json.loads(x) for x in self.http.get(f"/api/chats/{self.id}/live").text.splitlines()]

    def last(self, *states):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            message = self.get()["messages"][-1]
            if message["state"] in (states or ("done", "failed", "stopped")):
                return message
            time.sleep(0.01)
        raise AssertionError(message)

    def ask(self, text):
        assert self.post("answer", text=text).status_code == 200
        return self.last()


def test_answer_is_saved_with_speed_and_title(chat, world):
    message = chat.ask("  Привет,\nкак дела?  ")
    assert (message["content"], message["tokens"], message["speed"]) == ("Hello there", 2, 50.0)
    assert chat.get()["title"] == "Привет, как дела?"
    world.stop()
    world.start()
    chat.http = world.http
    assert [m["content"].strip() for m in chat.get()["messages"]] == ["Привет,\nкак дела?", "Hello there"]


def test_history_and_settings_reach_the_model(chat):
    settings = {"system_prompt": "Be kind", "temperature": 0.1, "max_tokens": 9, "context_length": 4096}
    chat.http.put(f"/api/chats/{chat.id}", json={"settings": settings})
    chat.ask("one")
    chat.ask("two")
    messages, params = FakeEngine.seen[-1]
    assert [m["content"] for m in messages] == ["Be kind", "one", "Hello there", "two"]
    assert (params.temperature, params.max_tokens, params.context) == (0.1, 9, 4096)
    chat.http.put(f"/api/chats/{chat.id}", json={"settings": {"max_tokens": None}})
    assert chat.get()["settings"]["max_tokens"] is None
    assert chat.get()["settings"]["temperature"] == 0.1


def test_context_is_not_longer_than_the_model_allows(chat):
    chat.http.put(f"/api/chats/{chat.id}", json={"settings": {"context_length": 1_000_000}})
    chat.ask("hi")
    assert FakeEngine.loads == [(A, 16384)]


def test_live_lines_add_up_to_the_answer(chat):
    FakeEngine.script = ["\n\nOne", 0.1, " two", 0.1, " three"]
    chat.post("answer", text="hi")
    lines = chat.lines()
    assert "".join(x["content"] for x in lines) == "One two three"
    assert lines[-1]["state"] == "done"
    assert chat.lines() == []


def test_regenerate_and_edit_drop_what_follows(chat):
    first = chat.ask("one")
    chat.ask("two")
    assert chat.post("answer", replace=first["id"]).status_code == 200
    chat.last()
    messages = chat.get()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["id"] != first["id"]
    chat.post("answer", replace=messages[0]["id"], text="changed")
    chat.last()
    assert [m["content"] for m in chat.get()["messages"]] == ["changed", "Hello there"]
    assert chat.post("answer", replace="nothing", text="x").status_code == 404
    assert chat.post("answer", text="  ").status_code == 400


def test_stop_keeps_the_text(chat):
    FakeEngine.script = ["Some", 30, " more"]
    chat.post("answer", text="hi")
    chat.last("writing")
    started = time.monotonic()
    message = chat.post("stop").json()["messages"][-1]
    assert time.monotonic() - started < 1
    assert (message["state"], message["content"]) == ("stopped", "Some")
    assert chat.http.get("/api/engine").json()["state"] == "ready"


def test_stop_while_loading_frees_the_memory(chat):
    FakeEngine.load_seconds = 30
    chat.post("answer", text="hi")
    chat.last("loading")
    assert chat.post("stop").json()["messages"][-1]["state"] == "stopped"
    assert FakeEngine.running == 0
    assert chat.http.get("/api/engine").json()["state"] == "none"


def test_other_chat_waits_and_then_switches_the_model(chat):
    FakeEngine.script = ["Some", 0.3]
    other = Chat(chat.http, B)
    chat.post("answer", text="hi")
    chat.last("writing")
    other.post("answer", text="hi")
    assert other.last("queued")["content"] == ""
    assert other.post("answer", text="again").json()["code"] == "busy"
    assert other.last()["state"] == "done"
    assert [m for m, _ in FakeEngine.loads] == [A, B]
    assert FakeEngine.running == 1


def test_crash_before_any_text_is_repeated(chat):
    FakeEngine.script = [EngineError("crashed", "boom")]
    assert chat.ask("hi")["content"] == "Again"
    assert len(FakeEngine.loads) == 2


def test_crash_keeps_the_text_and_restarts_the_engine(chat):
    FakeEngine.script = ["Half", EngineError("crashed", "boom")]
    message = chat.ask("hi")
    assert (message["state"], message["content"], message["error"]["code"]) == ("failed", "Half", "crashed")
    end = time.monotonic() + 3
    while chat.http.get("/api/engine").json()["state"] != "ready" and time.monotonic() < end:
        time.sleep(0.01)
    assert len(FakeEngine.loads) == 2
    assert FakeEngine.running == 1


def test_no_memory_unloads_and_does_not_repeat(chat):
    FakeEngine.script = [EngineError("out_of_memory", "No memory")]
    assert chat.ask("hi")["error"]["code"] == "out_of_memory"
    assert (len(FakeEngine.loads), FakeEngine.running) == (1, 0)


def test_too_big_model_needs_a_confirmation(chat, monkeypatch):
    monkeypatch.setattr("locai_server.variants.Variant.need", lambda self, context: 10**12)
    refused = chat.post("answer", text="hi")
    assert (refused.status_code, refused.json()["code"]) == (409, "wont_fit")
    assert chat.get()["messages"] == []
    assert chat.post("answer", text="hi", force=True).status_code == 200
    chat.last()
    # It is loaded already, so there is nothing to ask.
    assert chat.ask("more")["state"] == "done"


def test_missing_model(chat):
    assert Chat(chat.http, None).post("answer", text="hi").json()["code"] == "no_model"
    assert Chat(chat.http, "locai:me/none#x.gguf").post("answer", text="hi").status_code == 404


def test_find_rename_delete(chat):
    chat.ask("Рецепт БОРЩА")
    other = Chat(chat.http)
    other.http.put(f"/api/chats/{other.id}", json={"title": "Планы"})

    def found(q):
        return [c["title"] for c in chat.http.get("/api/chats", params={"q": q}).json()]

    assert found("борща") == ["Рецепт БОРЩА"]
    assert found("ПЛАН") == ["Планы"]
    assert found("%") == []
    assert len(found("")) == 2
    chat.http.delete(f"/api/chats/{chat.id}")
    assert found("") == ["Планы"]
    assert chat.http.get(f"/api/chats/{chat.id}").status_code == 404


def test_load_unload_and_delete_model(chat, world):
    http = chat.http
    assert http.post("/api/engine/load", json={"model_id": A}).json()["model_id"] == A
    end = time.monotonic() + 3
    while http.get("/api/engine").json()["state"] != "ready" and time.monotonic() < end:
        time.sleep(0.01)
    assert http.delete("/api/models", params={"id": A}).status_code == 200
    assert FakeEngine.running == 0
    assert not (world.models / "me/a").exists()
    http.post("/api/engine/load", json={"model_id": B})
    assert http.post("/api/engine/unload").json()["state"] == "none"
    assert FakeEngine.running == 0


def test_app_exit_unloads_the_model_and_keeps_partial_text(chat, world):
    FakeEngine.script = ["Some", 30]
    chat.post("answer", text="hi")
    chat.last("writing")
    world.stop()
    assert FakeEngine.running == 0
    world.start()
    chat.http = world.http
    assert (chat.last()["state"], chat.last()["content"]) == ("stopped", "Some")


def test_stop_before_the_answer_has_started(tmp_path):
    import asyncio

    from locai_server.chats import Chats
    from locai_server.engines import Model
    from locai_server.store import Store

    async def scenario():
        chats = Chats(Store(tmp_path / "x.db"), Runner(lambda: 0, FakeEngine))
        id = chats.create("x", {})["id"]
        chats.answer(id, Model("x", "x", "GGUF", None), 512, "hi", None)
        await chats.stop(id)
        assert not chats.active
        assert chats.get(id)["messages"][-1]["state"] == "stopped"

    asyncio.run(scenario())


def test_idle_model_is_unloaded(monkeypatch):
    import asyncio

    from locai_server.engines import Model

    async def scenario():
        minutes = 15
        runner = Runner(lambda: minutes, FakeEngine)
        monkeypatch.setattr(FakeEngine, "running", 0)
        async with runner.use(Model("x", "x", "GGUF", None), 512):
            pass
        await runner.unload_if_idle()
        assert runner.state == "ready"
        runner._last_used -= 15 * 60
        minutes = 0
        await runner.unload_if_idle()
        assert runner.state == "ready"
        minutes = 15
        await runner.unload_if_idle()
        assert runner.state == "none"

    asyncio.run(scenario())


def test_idle_minutes_setting(world):
    assert world.http.get("/api/preferences").json() == {"idle_minutes": 15}
    assert world.http.put("/api/preferences", json={"idle_minutes": 0}).json() == {"idle_minutes": 0}
    assert world.http.put("/api/preferences", json={"idle_minutes": -1}).status_code == 422


def test_guard_kills_the_program_when_the_server_is_gone():
    command = [sys.executable, "-m", "locai_server.engines.guard", "/bin/sh", "-c", "echo $$; exec sleep 60"]
    guard = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    pid = int(guard.stdout.readline())
    guard.stdin.close()
    assert guard.wait(5) == 137
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    guard.stdout.close()


def test_pinned_chats_come_first(chat):
    http = chat.http
    first = http.post("/api/chats", json={}).json()["id"]
    http.put(f"/api/chats/{first}", json={"title": "First"})
    http.put(f"/api/chats/{first}", json={"pinned": True})
    http.put(f"/api/chats/{chat.id}", json={"title": "Later"})
    assert [(c["title"], c["pinned"]) for c in http.get("/api/chats").json()] == [("First", True), ("Later", False)]
    http.put(f"/api/chats/{first}", json={"title": "Renamed"})
    assert http.get("/api/chats").json()[0]["pinned"]
    http.put(f"/api/chats/{first}", json={"pinned": False})
    assert not any(c["pinned"] for c in http.get("/api/chats").json())


def test_chats_of_the_first_version_can_be_pinned(tmp_path):
    import sqlite3

    from locai_server.store import Store

    db = sqlite3.connect(tmp_path / "x.db")
    db.execute(
        "CREATE TABLE chats (id TEXT PRIMARY KEY, title TEXT NOT NULL, model_id TEXT, settings TEXT NOT NULL, "
        "updated REAL NOT NULL)"
    )
    db.execute("INSERT INTO chats VALUES ('a', 'Old', NULL, '{}', 1), ('b', 'New', NULL, '{}', 2)")
    db.commit()
    db.close()
    store = Store(tmp_path / "x.db")
    store.pin_chat("a", True)
    store.save_chat({"id": "c", "title": "Third", "model_id": None, "settings": {}})
    store.close()
    assert [c["title"] for c in Store(tmp_path / "x.db").chats("")] == ["Old", "Third", "New"]
