"""Writes locai_server/data/catalog.json: sizes, hashes of revisions and memory facts come from Hugging Face.

uv run python tools/update_catalog.py
"""

import asyncio
import json
import sys
from dataclasses import asdict
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent.parent))
from locai_server.hub import Hub  # noqa: E402

LM, MLX = "lmstudio-community/", "mlx-community/"

# title, kind, note, repositories
ENTRIES = [
    ("Qwen3.5 9B", "text", "General chat. A good first model for 16–24 GB.",
     [LM + "Qwen3.5-9B-GGUF", MLX + "Qwen3.5-9B-MLX-4bit", MLX + "Qwen3.5-9B-MLX-8bit"]),
    ("Gemma 4 12B", "text", "General chat from Google.",
     [LM + "gemma-4-12B-it-GGUF", LM + "gemma-4-12B-it-MLX-4bit", LM + "gemma-4-12B-it-MLX-6bit",
      LM + "gemma-4-12B-it-MLX-8bit"]),
    ("gpt-oss 20B", "text", "Reasoning model from OpenAI. Only part of it works on each token, so it is fast.",
     [LM + "gpt-oss-20b-GGUF"]),
    ("Qwen3.5 4B", "text", "Small and fast.",
     [LM + "Qwen3.5-4B-GGUF", MLX + "Qwen3.5-4B-MLX-4bit", MLX + "Qwen3.5-4B-MLX-8bit"]),
    ("Gemma 4 E4B", "text", "Small and fast, from Google.",
     [LM + "gemma-4-E4B-it-GGUF", LM + "gemma-4-E4B-it-MLX-4bit", LM + "gemma-4-E4B-it-MLX-8bit"]),
    ("Qwen3.5 0.8B", "text", "Tiny. Useful to check that everything works.", ["ggml-org/Qwen3.5-0.8B-GGUF"]),
    ("Devstral Small 2 24B", "text", "Made for programming.", [MLX + "Devstral-Small-2-24B-Instruct-2512-4bit"]),
    ("Muse Glimmer 1.5 30B", "text", "Large general model.", [LM + "Muse-Glimmer-1.5-30B-GGUF"]),
    ("Qwen3.8 27B", "text", "Large general model.", [LM + "Qwen3.8-27B-GGUF", LM + "Qwen3.8-27B-MLX-4bit"]),
    ("Qwen4 35B A3B", "text", "Large model for Macs with 64 GB or more.", [LM + "Qwen4-35B-A3B-GGUF"]),
    *[
        (title, "image", note, [f"mflux-community/{name}-mflux-q{b}" for b in bits])
        for title, note, name, bits in [
            ("MOSS-Image SFT", "Good at written text, English and Chinese. 50 steps, or 8 with a LoRA.",
             "moss-image-sft", (3, 4, 5, 6, 8)),
            ("Z-Image Turbo", "Fast and realistic, few steps.", "z-image-turbo", (3, 4, 6, 8)),
            ("FLUX.2 klein 4B", "The smallest and fastest here.", "flux2-klein-4b", (3, 4, 6, 8)),
            ("FLUX 3 Image klein", "Strong at written text and layout. 16 steps.",
             "flux-3-image-klein", (4, 5, 6, 8)),
            ("Qwen-Image 2.1 Turbo", "Follows long prompts closely. 8 steps.",
             "qwen-image-2-1-turbo", (4, 5, 6, 8)),
            ("Krea 2 Turbo", "Wide range of styles.", "krea-2-turbo", (4, 6, 8)),
        ]
    ],
]  # fmt: skip

# Peak memory measured on a Mac by this project (README, “Замеры”), 1024x1024, low-memory mode.
MEASURED = {"mflux-community/moss-image-sft-mflux-q4": 7_620_000_000}


async def main() -> None:
    async with httpx.AsyncClient() as client:
        hub = Hub(client, lambda: None)
        repos = [repo for *_, names in ENTRIES for repo in names]
        described = dict(zip(repos, await asyncio.gather(*(hub.describe(r) for r in repos)), strict=True))
    result = []
    for title, kind, note, names in ENTRIES:
        variants = []
        for repo in names:
            info = described[repo]
            if info["gated"] or not info["variants"]:
                raise SystemExit(f"{repo}: gated or empty: {info['reason']}")
            for variant in info["variants"]:
                if variant.reason or variant.kind != kind:
                    raise SystemExit(f"{repo}: {variant.kind} {variant.reason}")
                variant.peak_bytes = MEASURED.get(repo)
                variants.append({"repo": repo, "revision": info["revision"], **asdict(variant)})
        licenses = {described[r]["license"] for r in names} - {None}
        result.append(
            {"title": title, "kind": kind, "note": note, "license": min(licenses, default=None), "variants": variants}
        )
        print(f"{title}: {licenses}", [(v["format"], v["quant"], round(v["size_bytes"] / 1e9, 1)) for v in variants])
    target = Path(__file__).parent.parent / "locai_server/data/catalog.json"
    target.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n")


asyncio.run(main())
