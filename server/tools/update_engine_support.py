"""Writes locai_server/data/engine_support.json. Run after changing engine versions:

uv run --extra engines python tools/update_engine_support.py
"""

import importlib.metadata
import json
import pkgutil
import re
import urllib.request
from pathlib import Path

import mlx_lm.models
import mlx_lm.utils
from mflux.models.common.config.model_config import AVAILABLE_MODELS

LLAMA_CPP = "b13368"  # v1.2.0

# Encoders, speech, draft and helper models: they load, but cannot chat.
NOT_CHAT = """clip bert modern-bert nomic-bert nomic-bert-moe neo-bert jina-bert-v2 jina-bert-v3 eurobert
gemma-embedding gemma-embedding2 gemma4-assistant llama-embed t5encoder wavtokenizer-dec dflash cohere_asr_v2 qwen3tts
pockettts moshi zonos3 kokoro tiny-voca (unknown)""".split()
MLX_HELPERS = "activations base bitlinear_layers cache gated_delta mla pipeline rope_utils ssm switch_layers".split()
# Editing, upscaling and ControlNet are outside the first version.
NOT_TEXT_TO_IMAGE = re.compile(r"edit|kontext|fill|redux|depth|controlnet|seedvr2")

source = urllib.request.urlopen(
    f"https://raw.githubusercontent.com/ggml-org/llama.cpp/{LLAMA_CPP}/src/llama-arch.cpp", timeout=30
).read()
architectures = re.findall(r'LLM_ARCH_\w+,\s*"([^"]+)"', source.decode())
modules = [m.name for m in pkgutil.iter_modules(mlx_lm.models.__path__)]
types = [m for m in modules if m not in MLX_HELPERS]
types += [old for old, new in mlx_lm.utils.MODEL_REMAPPING.items() if new in modules]
images = {
    key: {"repo": config.model_name, "guidance": bool(config.supports_guidance)}
    for key, config in sorted(AVAILABLE_MODELS.items())
    if not NOT_TEXT_TO_IMAGE.search(key)
}
result = {
    "versions": {
        "llama.cpp": LLAMA_CPP,
        **{name: importlib.metadata.version(name) for name in ("mlx-lm", "mflux", "mlx")},
    },
    "gguf": sorted(set(architectures) - set(NOT_CHAT)),
    "mlx": sorted(set(types)),
    "mflux": images,
}
target = Path(__file__).parent.parent / "locai_server/data/engine_support.json"
target.parent.mkdir(exist_ok=True)
target.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n")
print({k: len(v) for k, v in result.items()})
