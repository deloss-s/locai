"""Finds the models inside a list of files. Used both for Hugging Face repositories and for local folders."""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import mlx_config
from .budget import image_need, text_need

SUPPORT = json.loads((Path(__file__).parent / "data/engine_support.json").read_text())
MARKER = ".locai.json"  # written next to downloaded models

_SHARD = re.compile(r"^(?P<name>.+)-(?P<part>\d{5})-of-(?P<total>\d{5})\.gguf$")
# The compression name and whatever follows it: Q4_K_M, IQ3_S-mtp, MXFP4_MOE.
_QUANT = re.compile(r".*(?:^|[-_.])((?:(?:I?Q|TQ)\d|MXFP\d|BF16|F16|F32)(?:[-_.].*)?)$", re.IGNORECASE)
# Vision, draft and LoRA files that sit next to the model but are not models.
_HELPER = re.compile(r"^(mtp|dflash|draft)[-_.]|(^|[-_.])(mmproj|imatrix|lora|ngram)([-_.]|$)", re.IGNORECASE)
_PART = re.compile(r"\d{5}-of-\d{5}")
_MFLUX_FILE = re.compile(r"^(?:[\w-]+/)?\d+\.safetensors$")
_LORA_KEY = re.compile(rb'"[^"]*(?:lora_?(?:A|B|up|down)\b|lora[._](?:up|down)|lokr_w)[^"]*"')
_SIDECAR = (".json", ".jinja", ".txt", ".model")
_NOT_CHAT_TASKS = {
    "feature-extraction", "sentence-similarity", "text-ranking", "automatic-speech-recognition", "text-to-speech",
    "text-to-audio", "fill-mask", "token-classification", "text-classification", "object-detection", "text-to-video",
    "image-to-video", "depth-estimation",
}  # fmt: skip


@dataclass
class Variant:
    file: str | None  # first GGUF file, or None when the whole repository is one model
    kind: str  # text, image, lora
    format: str  # GGUF, MLX, mflux, LoRA
    quant: str
    bits: int | None
    files: list[str]
    size_bytes: int  # everything that gets downloaded
    weights_bytes: int
    cache: list | None = None
    context_length: int | None = None
    parts: dict = field(default_factory=dict)  # image models: text_encoder and rest
    base: str | None = None  # image models and LoRAs: mflux name
    peak_bytes: int | None = None
    reason: str | None = None  # why it cannot run

    @property
    def supported(self) -> bool:
        return self.reason is None

    def need(self, context: int) -> int:
        if self.peak_bytes:
            return self.peak_bytes
        if self.kind == "lora":
            return self.weights_bytes
        if self.kind == "image":
            return image_need(self.parts.get("text_encoder", 0), self.parts.get("rest", 0))
        return text_need(self.weights_bytes, self.cache, min(context, self.context_length or context))


def safe_path(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return bool(parts) and not path.startswith("/") and "\\" not in path and not any(p.startswith(".") for p in parts)


def _bits(quant: str) -> int | None:
    match = re.match(r"(?:I?Q|TQ|MXFP|BF|F)(\d+)", quant, re.IGNORECASE)
    return int(match[1]) if match else None


def gguf_variants(files: dict[str, int]) -> list[Variant]:
    groups: dict[str, list[str]] = {}
    totals: dict[str, int] = {}
    for path in sorted(files):
        name = PurePosixPath(path)
        if name.suffix.lower() != ".gguf" or _HELPER.search(name.name) or name.parent.name.upper() == "MTP":
            continue
        shard = _SHARD.match(path)
        stem = shard["name"] if shard else path[: -len(".gguf")]
        groups.setdefault(stem, []).append(path)
        if shard:
            totals[stem] = int(shard["total"])
    found = []
    for stem, paths in groups.items():
        name = PurePosixPath(stem).name
        match = _QUANT.match(name)
        quant = match[1] if match else name
        size = sum(files[p] for p in paths)
        missing = len(paths) != totals.get(stem, len(paths))
        found.append(
            Variant(
                paths[0],
                "text",
                "GGUF",
                quant,
                _bits(quant),
                paths,
                size,
                size,
                reason="Some files are missing" if missing else None,
            )  # fmt: skip
        )
    return found


def describe_gguf(variant: Variant, meta: dict | None, architecture: str | None = None) -> None:
    from .gguf import cache_layout

    arch = (meta or {}).get("general.architecture") or architecture
    if meta:
        variant.cache = cache_layout(meta)
        length = meta.get(f"{arch}.context_length")
        variant.context_length = length if isinstance(length, int) else None
    if variant.reason:
        return
    if not arch:
        variant.reason = "The file does not name its architecture"
    elif arch not in SUPPORT["gguf"]:
        variant.reason = f"llama.cpp in this app cannot chat with the “{arch}” architecture"


def mlx_variant(files: dict[str, int], config: dict | None) -> Variant | None:
    weights = [p for p in files if "/" not in p and p.endswith(".safetensors")]
    if not weights or config is None:
        return None
    sidecars = [p for p in files if "/" not in p and p.endswith(_SIDECAR) and safe_path(p)]
    size = sum(files[p] for p in weights)
    bits = mlx_config.bits(config)
    variant = Variant(
        None, "text", "MLX", f"{bits}-bit" if bits else "Other", bits, sorted(weights + sidecars),
        size + sum(files[p] for p in sidecars), size, mlx_config.cache_layout(config), mlx_config.context_length(config),
    )  # fmt: skip
    model_type = config.get("model_type")
    if config.get("model_file"):
        variant.reason = "It needs code from the model’s repository, and the app never runs such code"
    elif not model_type:
        variant.reason = "The model does not name its architecture"
    elif model_type not in SUPPORT["mlx"]:
        variant.reason = f"mlx-lm in this app does not support the “{model_type}” architecture"
    elif config.get("quantization_config") and not config.get("quantization"):
        variant.reason = "Compressed for another engine. Look for an MLX version"
    return variant


def _plain(name: str) -> str:
    name = re.sub(r"[-_ ]*mflux[-_ ]*(?:q\d+|bf16|\d+-?bit)?$", "", name.lower())
    return re.sub(r"[^a-z0-9]", "", name)


def mflux_base(names: list[str]) -> str | None:
    """Finds the mflux model from any of: mflux name, original repository, name of a converted copy."""
    for name in names:
        if name in SUPPORT["mflux"]:
            return name
    exact = {}
    for key, info in SUPPORT["mflux"].items():
        exact.setdefault(info["repo"].lower(), key)
    for name in names:
        if name.lower() in exact:
            return exact[name.lower()]
    plain = {_plain(key): key for key in SUPPORT["mflux"]}
    plain |= {_plain(info["repo"].split("/")[1]): exact[info["repo"].lower()] for info in SUPPORT["mflux"].values()}
    for name in names:
        if (key := plain.get(_plain(name.split("/")[-1]))) is not None:
            return key
    return None


def _image_bits(quant: str) -> int | None:
    return 16 if quant == "BF16" else int(quant.split("-")[0]) if quant.endswith("-bit") else None


def image_variant(files: dict[str, int], names: list[str]) -> Variant | None:
    """An image model saved by mflux. `names` are tried in order to find out which model it is."""
    weights = [p for p in files if _MFLUX_FILE.match(p)]
    folders = {p.split("/")[0] for p in weights if "/" in p}
    if not weights or not any(f.startswith("text_encoder") for f in folders):
        return None
    keep = [p for p in files if p.endswith(_SIDECAR) and safe_path(p)]
    text = sum(files[p] for p in weights if p.startswith("text_encoder"))
    total = sum(files[p] for p in weights)
    match = re.search(r"(?:[-_](?:q(\d+)|(\d+)-?bit)|(bf16))$", names[-1], re.IGNORECASE)
    quant = "Other" if not match else "BF16" if match[3] else f"{match[1] or match[2]}-bit"
    base = mflux_base(names)
    return Variant(
        None, "image", "mflux", quant, _image_bits(quant), sorted(weights + keep), total + sum(files[p] for p in keep), total,
        parts={"text_encoder": text, "rest": total - text}, base=base,
        reason=None if base else "This app only creates images from text, and does not know this model",
    )  # fmt: skip


def is_lora(header: bytes) -> bool:
    """Looks at the names of the weights in the first bytes of a .safetensors file."""
    return header[8:9] == b"{" and _LORA_KEY.search(header) is not None


def lora_files(files: dict[str, int]) -> list[str]:
    """Files that may be LoRAs, in a place where no whole model was found."""
    return [p for p in sorted(files) if p.endswith(".safetensors") and safe_path(p) and not _PART.search(p)]


def lora_variant(path: str, size: int, bases: list[str], known: bool = True) -> Variant:
    """`bases` are the models that the author names, if any."""
    base = mflux_base(bases)
    reason = None
    if not known:
        reason = "This file is not a LoRA"
    elif bases and base is None:
        reason = "It is made for a model that the image engine does not have"
    elif base and not SUPPORT["mflux"][base]["lora"]:
        reason = "The image engine cannot use LoRAs with this model"
    return Variant(
        path, "lora", "LoRA", PurePosixPath(path).stem, None, [path], size, size, base=base, reason=reason
    )  # fmt: skip


def why_nothing(files: dict[str, int], names: list[str]) -> str:
    """The reason to show for a repository without a usable model."""
    if mflux_base(names[:-1] or names) or any(p.endswith("model_index.json") for p in files):
        return "Original weights. Look for a ready mflux copy of this model"
    if any(p.endswith(".safetensors") for p in files):
        return "No engine in this app can read this layout"
    if any(p.endswith((".bin", ".pt", ".pth", ".ckpt", ".npz")) for p in files):
        return "Only .safetensors and .gguf files are allowed"
    return "There are no model files here"


def find_variants(
    files: dict[str, int], names: list[str], config: dict | None, meta: dict | None = None,
    architecture: str | None = None, task: str | None = None,
) -> list[Variant]:  # fmt: skip
    files = {p: size for p, size in files.items() if safe_path(p)}
    if image := image_variant(files, names):
        return [image]
    found = gguf_variants(files)
    for variant in found:
        describe_gguf(variant, meta, architecture)
    if not found and (mlx := mlx_variant(files, config)):
        found = [mlx]
    for variant in found:
        if task in _NOT_CHAT_TASKS and variant.supported:
            variant.reason = "This is not a chat model"
        elif task in ("text-to-image", "image-to-image"):
            variant.kind = "image"
            variant.reason = "The image engine needs an mflux copy of this model"
    return found
