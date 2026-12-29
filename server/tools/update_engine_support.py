"""Writes locai_server/data/engine_support.json. Run after changing engine versions:

uv run --extra engines python tools/update_engine_support.py
"""

import importlib
import importlib.metadata
import json
import pkgutil
import re
import urllib.request
from pathlib import Path

import mlx_lm.models
import mlx_lm.utils
from mflux.cli.capabilities import discover_commands
from mflux.cli.defaults.defaults import MODEL_INFERENCE_STEPS
from mflux.models.common.config.model_config import AVAILABLE_MODELS

LLAMA_CPP = "b13368"  # v1.2.0

# Encoders, speech, draft and helper models: they load, but cannot chat.
NOT_CHAT = """clip bert modern-bert nomic-bert nomic-bert-moe neo-bert jina-bert-v2 jina-bert-v3 eurobert
gemma-embedding gemma-embedding2 gemma4-assistant llama-embed t5encoder wavtokenizer-dec dflash cohere_asr_v2 qwen3tts
pockettts moshi zonos3 kokoro tiny-voca (unknown)""".split()
MLX_HELPERS = "activations base bitlinear_layers cache gated_delta mla pipeline rope_utils ssm switch_layers".split()
# Editing, upscaling and ControlNet are outside the first version.
NOT_TEXT_TO_IMAGE = re.compile(r"edit|kontext|fill|redux|depth|controlnet|seedvr2")

# Models that a command runs without naming them in its family.
ALSO = {"mflux-generate": ("dev", "schnell", "krea-dev"), "mflux-generate-krea2": ("krea-2-raw",),
        "mflux-generate-fibo": ("fibo-lite",), "mflux-generate-ideogram4": ("ideogram-4-fp8",)}  # fmt: skip


def command_options() -> dict[str, dict]:
    """How to run each model and which settings it has, read from the commands of mflux themselves."""
    found = {}
    for command, module_name in discover_commands():
        if NOT_TEXT_TO_IMAGE.search(command) or not command.startswith("mflux-generate") or "context" in command:
            continue
        module = importlib.import_module(module_name)
        parser = module.build_parser()
        flags = {flag for action in parser._actions for flag in action.option_strings}
        off = {**getattr(module, "IGNORED_OPTIONS", {}), **getattr(module, "REJECTED_OPTIONS", {})}
        rules = getattr(module, "CONDITIONAL_OPTIONS", {})

        def works(flag: str, key: str) -> bool:
            if flag not in flags or flag in off:
                return False
            condition = rules.get(flag, {}).get("condition", "")
            if "base" in condition:
                return "-base" in key
            if "supports guidance" in condition:
                return bool(AVAILABLE_MODELS[key].supports_guidance)
            return "must be" not in condition

        default = getattr(module, "DEFAULT_MODEL", None) or parser.get_default("model")
        guidance = parser.get_default("guidance") or getattr(module, "DEFAULT_GUIDANCE", None)
        for key in {default, *getattr(module, "FAMILY_MODELS", ()), *ALSO.get(command, ())}:
            if key not in AVAILABLE_MODELS:
                continue
            guided = works("--guidance", key) and bool(AVAILABLE_MODELS[key].supports_guidance)
            options = {
                "module": module_name,
                "steps": MODEL_INFERENCE_STEPS.get(key, 25) if works("--steps", key) else None,
                "guidance": guided,
                "default_guidance": guidance if guided else None,
                "negative": guided and works("--negative-prompt", key),
                "lora": works("--lora", key),
            }
            # A model can have a command of its own next to the shared one. The shared one names it only as a guest.
            if key not in found or key == default:
                found[key] = options
    return found


source = urllib.request.urlopen(
    f"https://raw.githubusercontent.com/ggml-org/llama.cpp/{LLAMA_CPP}/src/llama-arch.cpp", timeout=30
).read()
architectures = re.findall(r'LLM_ARCH_\w+,\s*"([^"]+)"', source.decode())
modules = [m.name for m in pkgutil.iter_modules(mlx_lm.models.__path__)]
types = [m for m in modules if m not in MLX_HELPERS]
types += [old for old, new in mlx_lm.utils.MODEL_REMAPPING.items() if new in modules]
options = command_options()
images = {
    key: {"repo": config.model_name, **options[key]}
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
