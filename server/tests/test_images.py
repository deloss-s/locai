import importlib
import json
import struct
import time

import pytest
from conftest import FakeEngine, gguf
from PIL import Image

from locai_server.engines.mflux_worker import arguments
from locai_server.variants import SUPPORT, is_lora

MOSS = "locai:mflux-community/moss-image-sft-mflux-q4"
KLEIN = "locai:mflux-community/flux2-klein-4b-mflux-q4"
TEXT = "locai:me/a#a.gguf"


def safetensors(*names, size=100):
    head = json.dumps({n: {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]} for n in names}).encode()
    return struct.pack("<Q", len(head)) + head + bytes(size)


LORA = safetensors("layers.0.q.lora_down.weight", "layers.0.q.lora_up.weight")


@pytest.fixture
def studio(world):
    for model in ("moss-image-sft-mflux-q4", "flux2-klein-4b-mflux-q4"):
        for part in ("text_encoder", "transformer"):
            folder = world.models / "mflux-community" / model / part
            folder.mkdir(parents=True)
            (folder / "0.safetensors").write_bytes(b"x" * 100)
    folder = world.models / "me/a"
    folder.mkdir(parents=True)
    (folder / "a.gguf").write_bytes(gguf())
    return Studio(world)


class Studio:
    def __init__(self, world):
        self.world = world

    def ask(self, prompt="a fox", model_id=MOSS, **more):
        return self.world.http.post("/api/images", json={"prompt": prompt, "model_id": model_id, **more})

    def list(self):
        return self.world.http.get("/api/images").json()

    def wait(self, count=1, states=("done", "failed")):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            items = self.list()
            if len(items) == count and all(i["state"] in states for i in items):
                return items
            time.sleep(0.01)
        raise AssertionError(items)

    def lora(self, name="me/style", base=None, data=LORA, file="style.safetensors"):
        folder = self.world.models / name
        folder.mkdir(parents=True)
        (folder / file).write_bytes(data)
        if base:
            (folder / ".locai.json").write_text(json.dumps({"base": base}))
        return f"locai:{name}#{file}"


def test_image_is_saved_with_its_settings(studio, world):
    made = studio.ask('Знак "ХЛЕБ", утро', seed=5, negative_prompt="blur")
    assert made.status_code == 200, made.text
    [item] = studio.wait()
    assert (item["steps"], item["guidance"], item["seed"], item["width"]) == (50, 3.0, 5, 1024)
    assert item["negative_prompt"] == "blur" and item["seconds"] is not None
    with Image.open(item["file"]) as image:
        saved = json.loads(image.text["parameters"])
    assert (saved["prompt"], saved["seed"], saved["steps"]) == ('Знак "ХЛЕБ", утро', 5, 50)
    assert str(world.data) not in json.dumps(saved)
    assert item["file"].endswith("Знак ХЛЕБ утро.png")
    assert world.http.get(f"/api/images/{item['id']}/file").content[:4] == b"\x89PNG"
    assert world.http.get(f"/api/images/{item['id']}/small").content[:2] == b"\xff\xd8"
    world.stop()
    world.start()
    assert studio.list() == [item]
    assert not list((world.data / "work").glob("*"))


def test_several_images_get_their_own_seeds_and_files(studio):
    studio.ask(count=3, seed=2**32 - 2)
    items = studio.wait(3)
    assert [i["seed"] for i in reversed(items)] == [2**32 - 2, 2**32 - 1, 0]
    assert len({i["file"] for i in items}) == 3


def test_settings_the_model_does_not_have_are_dropped(studio):
    studio.ask(model_id=KLEIN, guidance=5, negative_prompt="blur")
    [item] = studio.wait()
    assert (item["steps"], item["guidance"], item["negative_prompt"]) == (4, None, "")


def test_chat_and_images_share_one_queue(studio, world):
    chat = world.http.post("/api/chats", json={"model_id": TEXT}).json()["id"]
    FakeEngine.script = ["slow", 0.2]
    world.http.post(f"/api/chats/{chat}/answer", json={"text": "hi"})
    [item] = studio.ask().json()
    time.sleep(0.05)
    assert studio.list()[0]["state"] == "queued"
    assert world.http.post("/api/engine/unload").status_code == 409
    assert studio.wait()[0]["id"] == item["id"]
    assert [model for model, _ in FakeEngine.loads] == [TEXT, MOSS]


@pytest.mark.parametrize("pause", [0, 0.05])
def test_cancel_removes_the_job(studio, world, pause):
    FakeEngine.script = [5]
    made = studio.ask(count=2).json()
    time.sleep(pause)
    for item in reversed(made):
        assert world.http.delete(f"/api/images/{item['id']}").status_code == 200
    assert studio.list() == [] and FakeEngine.running == 0
    assert not world.pictures.exists() or not list(world.pictures.iterdir())
    FakeEngine.script = []
    studio.ask()
    assert studio.wait()[0]["state"] == "done"


def test_delete_removes_the_file_and_only_it(studio, world):
    studio.ask(count=2)
    first, second = studio.wait(2)
    world.http.delete(f"/api/images/{first['id']}")
    assert [str(p) for p in world.pictures.iterdir()] == [second["file"]]
    for p in world.pictures.iterdir():
        p.unlink()
    assert world.http.get(f"/api/images/{second['id']}/file").json()["code"] == "file_gone"
    assert world.http.delete(f"/api/images/{second['id']}").status_code == 200


def test_save_a_copy(studio, world, tmp_path):
    studio.ask()
    [item] = studio.wait()
    url = f"/api/images/{item['id']}/save"
    assert world.http.post(url, json={"path": str(tmp_path / "copy.png")}).status_code == 200
    assert (tmp_path / "copy.png").read_bytes()[:4] == b"\x89PNG"
    assert world.http.post(url, json={"path": item["file"]}).status_code == 200
    assert world.http.post(url, json={"path": "/no/such/folder/x.png"}).json()["code"] == "bad_folder"


def test_failure_keeps_the_prompt_and_the_next_image_works(studio):
    from locai_server.engines import EngineError

    FakeEngine.script = [EngineError("out_of_memory", "…")]
    studio.ask("a very large fox")
    [item] = studio.wait()
    assert (item["state"], item["prompt"], item["error"]["code"]) == ("failed", "a very large fox", "out_of_memory")
    assert "smaller size" in item["error"]["message"]
    FakeEngine.script = []
    studio.ask()
    assert studio.wait(2)[0]["state"] == "done"


def test_unfinished_image_is_marked_after_restart(studio, world):
    FakeEngine.script = [5]
    studio.ask("kept prompt")
    time.sleep(0.05)
    world.stop()
    world.start()
    [item] = studio.list()
    assert (item["state"], item["error"]["code"], item["prompt"]) == ("failed", "closed", "kept prompt")


def test_wrong_requests(studio, world):
    assert studio.ask("  ").json()["code"] == "empty"
    assert studio.ask(model_id=TEXT).json()["code"] == "wrong_kind"
    assert studio.ask(width=1000).status_code == 422
    assert studio.ask(loras=[{"id": "locai:no/lora#x.safetensors"}]).json()["code"] == "not_found"
    chat = world.http.post("/api/chats", json={"model_id": MOSS}).json()["id"]
    assert world.http.post(f"/api/chats/{chat}/answer", json={"text": "hi"}).json()["code"] == "wrong_kind"


def test_a_larger_image_needs_more_memory(studio):
    refused = studio.ask(width=2048, height=2048)
    assert refused.status_code == 409 and refused.json()["code"] == "wont_fit"
    assert studio.ask(width=2048, height=2048, force=True).status_code == 200


def test_loras(studio, world):
    ours, theirs = studio.lora("me/ours", "moss-image-sft"), studio.lora("me/theirs", "z-image-turbo")
    unknown = studio.lora("me/unknown")
    studio.lora("me/not-a-lora", data=safetensors("layers.0.weight"))
    models = {m["id"]: m for m in world.http.get("/api/models").json() if m["kind"] == "lora"}
    assert set(models) == {ours, theirs, unknown}
    assert models[ours]["options"]["family"] == SUPPORT["mflux"]["moss-image-sft"]["module"]
    assert studio.ask(loras=[{"id": theirs}]).json()["code"] == "wrong_lora"
    studio.ask(loras=[{"id": ours, "strength": 0.5}, {"id": unknown}])
    [item] = studio.wait()
    assert [(x["name"], x["strength"]) for x in item["loras"]] == [("ours", 0.5), ("unknown", 1)]
    given = FakeEngine.seen[-1][1].loras
    assert [x["path"] for x in given] == [str(world.models / f"me/{n}/style.safetensors") for n in ("ours", "unknown")]
    assert world.http.delete("/api/models", params={"id": ours}).json()["freed_bytes"] > 0
    assert not (world.models / "me/ours").exists()


def test_add_a_lora_from_a_file(studio, world, tmp_path):
    source = tmp_path / "My style #1.safetensors"
    source.write_bytes(LORA)
    add = lambda path: world.http.post("/api/loras", json={"path": str(path)})  # noqa: E731
    id = add(source).json()["id"]
    assert id == "locai:my-loras/My-style-1#My-style-1.safetensors"
    assert id in {m["id"] for m in world.http.get("/api/models").json()}
    assert source.exists()
    assert add(source).json()["code"] == "installed"
    source.write_bytes(safetensors("layers.0.weight"))
    assert add(source).json()["code"] == "bad_file"
    assert add("/etc/hosts").json()["code"] == "bad_file"


def test_download_a_lora(world):
    files = {"style.safetensors": LORA, "other.safetensors": safetensors("latent.Q"), "README.md": b"hi"}
    world.hub.add("me/style", files, cardData={"base_model": "OpenMOSS-Team/MOSS-Image-SFT"})
    [entry] = world.http.get("/api/search", params={"q": "me/style"}).json()
    assert entry["kind"] == "lora" and [v["file"] for v in entry["variants"]] == ["style.safetensors"]
    assert world.download("me/style", "style.safetensors").status_code == 200
    world.wait_state("completed")
    [lora] = [m for m in world.http.get("/api/models").json() if m["kind"] == "lora"]
    assert lora["base"] == "moss-image-sft"


def test_lora_for_an_unknown_model_cannot_be_downloaded(world):
    world.hub.add("me/sdxl", {"a.safetensors": LORA}, cardData={"base_model": "stabilityai/sdxl"}, tags=["lora"])
    [entry] = world.http.get("/api/search", params={"q": "me/sdxl"}).json()
    assert entry["variants"][0]["label"] == "Unsupported"
    assert world.download("me/sdxl", "a.safetensors").json()["code"] == "unsupported"


def test_lora_header():
    assert is_lora(LORA) and is_lora(safetensors("a.lora_A.default.weight")) and is_lora(safetensors("a.lokr_w1"))
    assert not is_lora(safetensors("model.explorer.weight")) and not is_lora(b"") and not is_lora(b"PK\x03\x04 lora_A")


def test_arguments_for_mflux(tmp_path):
    job = {"model": "/m", "base": "krea-2", "prompt": "-", "negative_prompt": "", "width": 512, "height": 256,
           "steps": None, "guidance": 1.0, "seed": 0, "loras": [{"path": "/l", "strength": 0.5}],
           "compressed": True}  # fmt: skip
    given = arguments(job, tmp_path / "x.png")
    assert "--prompt=- " in given and "--seed=0" in given and "--guidance=1.0" in given
    assert not [x for x in given if x.startswith(("--steps", "--negative"))]
    assert given[given.index("--lora") + 1 :][:2] == ["/l", "0.5"] and "--no-bake-lora" in given


def test_every_model_accepts_our_arguments(tmp_path, monkeypatch):
    """Runs only the parsers of mflux, without weights."""
    config = pytest.importorskip("mflux.models.common.config.model_config")
    style = tmp_path / "style.safetensors"
    style.write_bytes(LORA)
    for base, options in SUPPORT["mflux"].items():
        lora = [{"path": str(style), "strength": 0.5}] if options["lora"] else []
        job = {"model": str(tmp_path), "base": base, "prompt": "a", "seed": 1, "width": 1024, "height": 1024,
               "negative_prompt": "b" if options["negative"] else "", "steps": options["steps"],
               "guidance": options["default_guidance"], "loras": lora, "compressed": True}  # fmt: skip
        monkeypatch.setattr("sys.argv", ["mflux", *arguments(job, tmp_path / "x.png")])
        args = importlib.import_module(options["module"]).build_parser().parse_args()
        assert args.low_ram and args.seed == [1] and args.width == 1024, base
        assert options["steps"] is None or args.steps == options["steps"], base
        assert base in config.AVAILABLE_MODELS[base].aliases, base
