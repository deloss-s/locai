import importlib.metadata
import json

import pytest
from conftest import GPU_LIMIT, gguf

from locai_server import gguf as gguf_reader
from locai_server import mlx_config
from locai_server.advice import from_catalog, judge, suggest
from locai_server.app import CATALOG
from locai_server.budget import label_for
from locai_server.errors import AppError
from locai_server.hub import parse_reference
from locai_server.variants import SUPPORT, find_variants, gguf_variants, mflux_base, why_nothing

QWEN = {"model_type": "qwen3_5", "quantization": {"bits": 4}, "text_config": {
    "num_hidden_layers": 4, "num_attention_heads": 16, "num_key_value_heads": 4, "head_dim": 256,
    "layer_types": ["linear_attention"] * 3 + ["full_attention"], "max_position_embeddings": 262144}}  # fmt: skip


def test_gguf_header_also_when_cut_short():
    data = gguf()
    meta = gguf_reader.read_metadata(data)
    assert gguf_reader.cache_layout(meta) == [[8, 4096, None]]
    assert gguf_reader.read_metadata(data[:120])["general.architecture"] == "qwen35"
    for bad in (b"", b"GGUF", b"PK\x03\x04" + data):
        with pytest.raises(ValueError):
            gguf_reader.read_metadata(bad)


def test_mlx_cache_skips_linear_layers():
    assert mlx_config.cache_layout(QWEN) == [[1, 4096, None]]
    assert mlx_config.cache_layout({"model_type": "x"}) is None


def test_gguf_files_are_grouped_and_helpers_skipped():
    sizes = {"a-Q4_K_M.gguf": 5, "a-Q8_0-00001-of-00002.gguf": 4, "a-Q8_0-00002-of-00002.gguf": 3, "mmproj-a-BF16.gguf": 1,
             "MTP/x-Q8_0.gguf": 1, "a-lora-r2-F16.gguf": 1, "a-IQ3_S-00001-of-00002.gguf": 2, "a-UD-Q2_K-mtp.gguf": 2}  # fmt: skip
    found = {v.quant: v for v in gguf_variants(sizes)}
    assert set(found) == {"Q4_K_M", "Q8_0", "IQ3_S", "Q2_K-mtp"}
    assert found["Q8_0"].size_bytes == 7 and len(found["Q8_0"].files) == 2 and found["Q8_0"].bits == 8
    assert found["IQ3_S"].reason == "Some files are missing"


@pytest.mark.parametrize(
    ("config", "reason"),
    [
        (QWEN, None),
        ({**QWEN, "model_type": "nobody_knows"}, "nobody_knows"),
        ({**QWEN, "model_file": "evil.py"}, "never runs such code"),
        ({"model_type": "llama", "quantization_config": {"quant_method": "gptq"}}, "another engine"),
    ],
)
def test_mlx_support(config, reason):
    files = {"model.safetensors": 9, "config.json": 1, "tokenizer.json": 1, "run.py": 1, "x.bin": 1, "sub/y.json": 1}
    (variant,) = find_variants(files, ["a/b"], config)
    assert variant.files == ["config.json", "model.safetensors", "tokenizer.json"]
    assert (variant.reason is None) if reason is None else reason in variant.reason


def test_image_models():
    files = {"transformer/0.safetensors": 30, "text_encoder/0.safetensors": 50, "vae/0.safetensors": 2,
             "tokenizer/tokenizer.json": 1, "README.md": 1}  # fmt: skip
    (v,) = find_variants(files, ["Tongyi-MAI/Z-Image-Turbo", "mflux-community/z-image-turbo-mflux-q4"], None)
    assert (v.kind, v.base, v.quant, v.bits) == ("image", "z-image-turbo", "4-bit", 4)
    assert v.parts == {"text_encoder": 50, "rest": 32} and "README.md" not in v.files
    assert mflux_base(["someone/moss-image-sft-mflux-q8"]) == "moss-image-sft"
    (edit,) = find_variants(files, ["x/qwen-image-edit-2511-mflux-q4"], None)
    assert not edit.supported


def test_reasons_for_repositories_without_models():
    assert "Only .safetensors" in why_nothing({"model.bin": 1}, ["a/b"])
    assert "mflux copy" in why_nothing({"model_index.json": 1, "x.safetensors": 1}, ["a/b"])
    assert "no model files" in why_nothing({"README.md": 1}, ["a/b"])


def test_unsafe_paths_are_ignored():
    assert find_variants({"../a-Q4_K.gguf": 1, "/b-Q4_K.gguf": 1, ".x/c-Q4_K.gguf": 1}, ["a/b"], None) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a/b", ("a/b", None)),
        (" https://huggingface.co/a/b/ ", ("a/b", None)),
        ("hf.co/a/b/tree/main", ("a/b", None)),
        ("https://huggingface.co/a/b/blob/main/sub/m-Q4_K.gguf?download=true", ("a/b", "sub/m-Q4_K.gguf")),
    ],
)
def test_links(text, expected):
    assert parse_reference(text) == expected


@pytest.mark.parametrize("text", ["https://evil.com/a/b", "a", "../..", "https://huggingface.co/datasets/a/b", "a/.."])
def test_bad_links(text):
    with pytest.raises(AppError):
        parse_reference(text)


def test_catalog_on_a_24_gb_mac():
    labels = {}
    for entry in CATALOG:
        variants = [from_catalog(v) for v in entry["variants"]]
        assert all(v.supported and v.files and v.kind == entry["kind"] for v in variants)
        pick = judge(variants[suggest(variants, GPU_LIMIT)], GPU_LIMIT, True)
        labels[entry["title"]] = (pick["format"], pick["quant"], pick["label"])
        fitting = [v for v in variants if label_for(v.need(8192), GPU_LIMIT, True) == "Recommended"]
        assert not fitting or pick["label"] == "Recommended"
    assert labels["Qwen3.5 9B"] == ("MLX", "8-bit", "Recommended")
    assert labels["MOSS-Image SFT"] == ("mflux", "8-bit", "Recommended")
    assert labels["Qwen3.8 27B"] == ("MLX", "4-bit", "Tight")
    assert labels["Qwen4 35B A3B"][2] == "Won’t fit"


def test_support_list_matches_the_pinned_engines():
    try:
        installed = {n: importlib.metadata.version(n) for n in ("mlx-lm", "mflux", "mlx")}
    except importlib.metadata.PackageNotFoundError:
        pytest.skip("engines are not installed")
    versions = dict(SUPPORT["versions"])
    versions.pop("llama.cpp")
    assert installed == versions, "run tools/update_engine_support.py"
    json.dumps(SUPPORT)
