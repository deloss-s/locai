import json

import pytest
from conftest import big, gguf
from test_variants import QWEN

REPO, Q4, Q8 = "me/tiny-GGUF", "tiny-Q4_K_M.gguf", "tiny-Q8_0.gguf"
MLX = "me/tiny-mlx"


@pytest.fixture
def stocked(world):
    world.hub.add(REPO, {Q4: gguf(), Q8: gguf(weights=9000), "README.md": b"hi"})
    world.hub.add(
        MLX, {"model.safetensors": b"w" * 4000, "config.json": QWEN, "tokenizer.json": b"{}", "hack.py": b"x"}
    )
    return world


def put(root, repo, files):
    for name, data in files.items():
        path = root / repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def test_download_gguf_and_delete(stocked):
    w = stocked
    assert w.download(REPO, Q4).status_code == 200
    w.wait_state("completed")
    assert (w.models / REPO / Q4).read_bytes() == gguf()
    assert not list((w.models / ".downloads").iterdir())
    (model,) = w.http.get("/api/models").json()
    assert (model["repo"], model["quant"], model["label"], model["source"]) == (REPO, "Q4_K_M", "Fits", "locai")
    assert w.download(REPO, Q4).json()["code"] == "installed"

    plan = w.http.get("/api/models/deletion", params={"id": model["id"]}).json()
    assert plan["freed_bytes"] >= len(gguf())
    assert w.http.delete("/api/models", params={"id": model["id"]}).json()["freed_bytes"] == plan["freed_bytes"]
    assert w.http.get("/api/models").json() == []
    assert not (w.models / "me").exists()
    assert w.download(REPO, Q4).status_code == 200  # can be downloaded again
    w.wait_state("completed")


def test_deleting_one_variant_keeps_the_other(stocked):
    w = stocked
    for file in (Q4, Q8):
        w.download(REPO, file)
        w.wait(lambda d, f=file: d["file"] == f and d["state"] == "completed")
    w.http.delete("/api/models", params={"id": f"locai:{REPO}#{Q4}"})
    assert [m["file"] for m in w.http.get("/api/models").json()] == [Q8]
    w.http.delete("/api/models", params={"id": f"locai:{REPO}#{Q8}"})
    assert not (w.models / REPO).exists()


def test_mlx_download_takes_only_data_files(stocked):
    stocked.download(MLX)
    stocked.wait_state("completed")
    names = {p.name for p in (stocked.models / MLX).iterdir()}
    assert names == {"model.safetensors", "config.json", "tokenizer.json", ".locai.json"}


def test_dropped_connection_continues_from_the_same_byte(stocked):
    w = stocked
    w.hub.cut = 1500
    w.download(REPO, Q4)
    w.wait_state("completed")
    ranges = [r.headers.get("range") for r in w.hub.requests if r.url.host == "cdn.test"]
    assert "bytes=1500-" in ranges and "bytes=3000-" in ranges
    assert (w.models / REPO / Q4).read_bytes() == gguf()


def test_waits_without_network_and_goes_on_after_restart(stocked):
    w = stocked
    w.hub.cut = 1500
    w.hub.on_file = lambda f: setattr(w.hub, "offline", True) if f == Q4 and w.hub.armed else None
    w.hub.armed = False
    w.http.get("/api/search", params={"q": REPO})
    w.hub.armed = True
    w.download(REPO, Q4)
    item = w.wait(lambda d: d["waiting_for_network"])
    assert item["done"] == 1500 and item["state"] == "downloading"

    w.stop()  # the app quits in the middle
    w.hub.offline, w.hub.on_file, w.hub.cut = False, None, None
    w.hub.requests.clear()
    w.start()
    w.wait_state("completed")
    ranges = [r.headers.get("range") for r in w.hub.requests if r.url.host == "cdn.test"]
    assert ranges == ["bytes=1500-"]
    assert (w.models / REPO / Q4).read_bytes() == gguf()


def test_stop_during_the_final_move(stocked, monkeypatch):
    import locai_server.downloads as d

    w, real, moved = stocked, d.os.replace, []

    def replace_once(a, b):
        if moved:
            raise OSError("power cut")
        moved.append(b)
        real(a, b)

    monkeypatch.setattr(d.os, "replace", replace_once)
    w.download(MLX)
    w.wait_state("failed")
    monkeypatch.setattr(d.os, "replace", real)
    w.hub.requests.clear()
    w.http.post(f"/api/downloads/{w.http.get('/api/downloads').json()[0]['id']}/resume")
    w.wait_state("completed")
    assert not w.hub.requests  # nothing is downloaded twice
    assert w.http.get("/api/models").json()[0]["label"] == "Fits"


def test_pause_resume_cancel(stocked):
    w = stocked
    w.hub.cut = 1500
    w.http.get("/api/search", params={"q": REPO})
    w.hub.on_file = lambda _: setattr(w.hub, "offline", True)
    id = w.download(REPO, Q4).json()["id"]
    w.wait(lambda d: d["waiting_for_network"])
    w.http.post(f"/api/downloads/{id}/pause")
    assert w.wait_state("paused")["done"] == 1500
    w.stop()
    w.start()
    assert w.http.get("/api/downloads").json()[0]["state"] == "paused"  # stays paused after a restart
    w.hub.offline, w.hub.cut, w.hub.on_file = False, None, None
    w.http.post(f"/api/downloads/{id}/resume")
    w.wait_state("completed")

    w.http.delete(f"/api/downloads/{id}")  # hiding a finished download keeps the model
    assert w.http.get("/api/downloads").json() == [] and len(w.http.get("/api/models").json()) == 1

    w.hub.offline = False
    w.hub.on_file = lambda _: setattr(w.hub, "offline", True)
    id = w.download(REPO, Q8).json()["id"]
    w.wait(lambda d: d["state"] == "downloading")
    w.http.delete(f"/api/downloads/{id}")
    assert w.http.get("/api/downloads").json() == []
    assert not (w.models / ".downloads" / id).exists()


def test_damaged_file_is_never_installed(stocked):
    stocked.http.get("/api/search", params={"q": REPO})
    stocked.hub.corrupt = Q4
    stocked.download(REPO, Q4)
    assert stocked.wait_state("failed")["error"]["code"] == "checksum"
    assert stocked.http.get("/api/models").json() == []


def test_disk_space_rules(stocked):
    w, size = stocked, len(gguf())
    w.free = size - 1
    assert w.download(REPO, Q4, ["low_disk", "wont_fit"]).json()["code"] == "no_space"
    w.free = size + 9_999_999_999
    answer = w.download(REPO, Q4).json()
    assert [x["code"] for x in answer["warnings"]] == ["low_disk"]
    assert w.http.get("/api/downloads").json() == []
    assert w.download(REPO, Q4, ["low_disk"]).status_code == 200


def test_wont_fit_needs_confirmation(stocked, monkeypatch):
    from locai_server.variants import Variant

    monkeypatch.setattr(Variant, "need", lambda self, context: big(30))
    assert [x["code"] for x in stocked.download(REPO, Q4).json()["warnings"]] == ["wont_fit"]
    assert stocked.download(REPO, Q4, ["wont_fit"]).status_code == 200


def test_unsupported_cannot_be_downloaded(world):
    world.hub.add("me/odd-GGUF", {"odd-Q4_K.gguf": gguf(arch="nobody")})
    (entry,) = world.http.get("/api/search", params={"q": "me/odd-GGUF"}).json()
    assert entry["variants"][0]["label"] == "Unsupported" and "nobody" in entry["variants"][0]["reason"]
    answer = world.download("me/odd-GGUF", "odd-Q4_K.gguf", ["wont_fit", "low_disk"])
    assert answer.json()["code"] == "unsupported"


def test_gated_model_asks_for_a_token(stocked):
    w = stocked
    w.http.get("/api/search", params={"q": MLX})
    w.hub.gated = True
    w.download(MLX)
    assert w.wait_state("failed")["error"]["code"] == "needs_access"
    assert w.http.put("/api/token", json={"token": "nope"}).json()["code"] == "bad_token"
    assert w.http.put("/api/token", json={"token": " hf_test "}).json() == {"saved": True}
    w.http.post(f"/api/downloads/{w.http.get('/api/downloads').json()[0]['id']}/resume")
    w.wait_state("completed")
    assert "hf_test" not in w.http.get("/api/token").text


def test_offline(stocked):
    stocked.hub.offline = True
    answer = stocked.http.get("/api/search", params={"q": "qwen"})
    assert answer.status_code == 503 and answer.json()["code"] == "offline"
    assert len(stocked.http.get("/api/discover").json()) > 10  # the catalog works without network


def test_lmstudio_models_are_listed_but_never_deleted(world):
    put(world.lmstudio, "me/local", {"config.json": json.dumps(QWEN).encode(), "model.safetensors": b"w" * 100})
    before = sorted(p.stat().st_mtime_ns for p in world.lmstudio.rglob("*"))
    (model,) = world.http.get("/api/models").json()
    assert model["source"] == "lmstudio"
    assert world.http.delete("/api/models", params={"id": model["id"]}).json()["code"] == "read_only"
    # The same name in the app's folder must not reach LM Studio, not even through a link.
    (world.models / "me").symlink_to(world.lmstudio / "me")
    assert world.http.delete("/api/models", params={"id": "locai:me/local"}).status_code == 404
    assert sorted(p.stat().st_mtime_ns for p in world.lmstudio.rglob("*")) == before
    (world.models / "me").unlink()
    world.http.put("/api/storage", json={"lmstudio_connected": False})
    assert world.http.get("/api/models").json() == []


@pytest.mark.parametrize("id", ["locai:../lmstudio", "locai:me/..", "locai:me", "locai:", "x", "locai:a/b/c"])
def test_odd_ids_delete_nothing(world, id):
    put(world.lmstudio, "me/local", {"model.safetensors": b"w"})
    assert world.http.delete("/api/models", params={"id": id}).status_code in (403, 404)
    assert (world.lmstudio / "me/local/model.safetensors").exists()


def test_incomplete_local_model_is_marked(world):
    index = {"weight_map": {"a": "model-00001-of-00002.safetensors", "b": "model-00002-of-00002.safetensors"}}
    put(world.models, "me/half", {"config.json": json.dumps(QWEN).encode(), "model-00001-of-00002.safetensors": b"w",
        "model.safetensors.index.json": json.dumps(index).encode()})  # fmt: skip
    (model,) = world.http.get("/api/models").json()
    assert (model["label"], model["reason"]) == ("Unsupported", "Some files are missing")


def test_clean_up_removes_only_unfinished(stocked):
    w = stocked
    w.download(REPO, Q8)
    w.wait_state("completed")
    w.hub.cut, w.hub.on_file = 1500, lambda _: setattr(w.hub, "offline", True)
    id = w.download(REPO, Q4).json()["id"]
    w.wait(lambda d: d["waiting_for_network"])
    w.http.post(f"/api/downloads/{id}/pause")
    put(w.models, ".downloads/orphan", {"x": b"1" * 5000})
    assert w.http.get("/api/storage").json()["incomplete_bytes"] > 5000
    assert w.http.post("/api/storage/clean").json()["incomplete_bytes"] == 0
    assert [d["state"] for d in w.http.get("/api/downloads").json()] == ["completed"]
    assert [m["file"] for m in w.http.get("/api/models").json()] == [Q8]


def test_models_folder_must_be_separate_from_lmstudio(world, tmp_path):
    inside = world.lmstudio / "inner"
    inside.mkdir()
    for bad in (world.lmstudio, inside, tmp_path, tmp_path / "missing", "relative"):
        assert world.http.put("/api/storage", json={"models_dir": str(bad)}).json()["code"] == "bad_folder"
    other = tmp_path / "other"
    other.mkdir()
    assert world.http.put("/api/storage", json={"models_dir": str(other)}).json()["models_dir"] == str(other)
