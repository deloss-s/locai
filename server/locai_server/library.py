"""Models on disk: the app's own folder and the LM Studio folder, which is only ever read."""

import json
import os
import re
import shutil
from pathlib import Path

from .errors import AppError
from .gguf import HEADER_BYTES, read_metadata
from .variants import MARKER, Variant, find_variants, is_lora, lora_files, lora_variant

OWN, LM_STUDIO = "locai", "lmstudio"
PARTIAL_DIR = ".downloads"
MY_LORAS = "my-loras"  # LoRAs added from a file on this Mac
LORA_HEADER = 4096


def _read_json(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def _files(folder: Path) -> dict[str, int]:
    found = {}
    for root, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in names:
            path = Path(root, name)
            try:
                found[path.relative_to(folder).as_posix()] = path.stat().st_size
            except OSError:
                continue
    return found


def _header(path: Path) -> dict | None:
    try:
        with path.open("rb") as f:
            return read_metadata(f.read(HEADER_BYTES))
    except (OSError, ValueError):
        return None


def _missing_weights(folder: Path, files: dict[str, int]) -> bool:
    for index in (p for p in files if p.endswith(".safetensors.index.json")):
        parent = Path(index).parent
        weights = (_read_json(folder / index) or {}).get("weight_map")
        if isinstance(weights, dict) and any((parent / str(w)).as_posix() not in files for w in set(weights.values())):
            return True
    return False


def _variants(folder: Path, repo: str) -> list[Variant]:
    files = _files(folder)
    marker = _read_json(folder / MARKER) or {}
    saved = _read_json(folder / "mflux_model.json") or {}
    names = [n for n in (saved.get("model_name"), marker.get("base"), repo) if isinstance(n, str)]
    ggufs = [p for p in sorted(files) if p.lower().endswith(".gguf")]
    config = _read_json(folder / "config.json") if not ggufs else None
    found = find_variants(files, names, config)
    for variant in found:
        if variant.format == "GGUF":
            # Every file gets its own header here: a local folder can hold unrelated models.
            single = {p: files[p] for p in variant.files}
            described = find_variants(single, names, None, _header(folder / variant.file))
            if described:
                variant.__dict__.update(described[0].__dict__)
        elif variant.supported and _missing_weights(folder, files):
            variant.reason = "Some files are missing"
    if not found:
        ours = bool(marker)  # downloaded as a LoRA, so it is shown whatever is inside
        bases = [marker["base"]] if isinstance(marker.get("base"), str) else []
        for path in lora_files(files):
            known = is_lora(_head(folder / path))
            if known or ours:
                found.append(lora_variant(path, files[path], bases, known))
    return found


def _head(path: Path) -> bytes:
    try:
        with path.open("rb") as f:
            return f.read(LORA_HEADER)
    except OSError:
        return b""


def add_lora(root: Path, source: Path) -> str:
    """Copies a LoRA file into the models folder. Returns its id."""
    if source.suffix.lower() != ".safetensors" or not source.is_file():
        raise AppError("bad_file", "Choose a .safetensors file")
    if not is_lora(_head(source)):
        raise AppError("bad_file", "This file is not a LoRA")
    name = re.sub(r"[^\w-]+", "-", source.stem).strip("-") or "lora"
    folder, file = root / MY_LORAS / name, f"{name}.safetensors"
    if (folder / file).exists():
        raise AppError("installed", "A LoRA with this name is already here", 409)
    if source.stat().st_size > shutil.disk_usage(root).free:
        raise AppError("no_space", "There is not enough free disk space")
    folder.mkdir(parents=True, exist_ok=True)
    partial = folder / ".copying"
    try:
        shutil.copyfile(source, partial)
        os.replace(partial, folder / file)
    finally:
        partial.unlink(missing_ok=True)
    return model_id(OWN, f"{MY_LORAS}/{name}", file)


def model_id(source: str, repo: str, file: str | None) -> str:
    return f"{source}:{repo}" + (f"#{file}" if file else "")


def scan(root: Path, source: str) -> list[dict]:
    """Every model under root/<author>/<model>."""
    models = []
    if not root.is_dir():
        return models
    for author in sorted(p for p in root.iterdir() if not p.name.startswith(".") and p.is_dir()):
        try:
            folders = sorted(p for p in author.iterdir() if not p.name.startswith(".") and p.is_dir())
        except OSError:
            continue
        for folder in folders:
            repo = f"{author.name}/{folder.name}"
            for variant in _variants(folder, repo):
                models.append(
                    {"id": model_id(source, repo, variant.file), "source": source, "repo": repo, "variant": variant}
                )
    return models


def _folder(root: Path, id: str) -> tuple[Path, str, str | None]:
    source, _, rest = id.partition(":")
    repo, _, file = rest.partition("#")
    if source != OWN:
        raise AppError("read_only", "The app never deletes models from the LM Studio folder", 403)
    parts = repo.split("/")
    if len(parts) != 2 or any(not p or p.startswith(".") for p in parts):
        raise AppError("not_found", "There is no such model", 404)
    folder = root / parts[0] / parts[1]
    # A link inside the folder could lead to someone else's files, for example to LM Studio.
    if folder.is_symlink() or folder.parent.is_symlink() or not folder.is_dir():
        raise AppError("not_found", "There is no such model", 404)
    return folder, repo, file or None


def deletion(root: Path, id: str) -> tuple[Path, list[Path], int]:
    """The model's folder, what to remove and how many bytes that frees."""
    folder, repo, file = _folder(root, id)
    variants = _variants(folder, repo)
    target = next((v for v in variants if v.file == file), None)
    if target is None:
        raise AppError("not_found", "There is no such model", 404)
    everything = [Path(r, n) for r, _, names in os.walk(folder) for n in names]
    if len(variants) == 1:
        remove = everything  # nobody else needs the tokenizer, configs and other leftovers
    else:
        remove = [folder / p for p in target.files]
    freed = 0
    for path in remove:
        info = path.lstat()
        if info.st_nlink == 1:
            freed += info.st_blocks * 512
    return folder, remove, freed


def delete(root: Path, id: str) -> int:
    folder, remove, freed = deletion(root, id)
    for path in remove:
        path.unlink(missing_ok=True)
    for current, _, _ in os.walk(folder, topdown=False):
        if not os.listdir(current):
            os.rmdir(current)
    author = folder.parent
    leftovers = {p.name for p in author.iterdir()}
    if leftovers <= {".DS_Store"}:
        shutil.rmtree(author)
    return freed


def folder_size(path: Path) -> int:
    return sum(Path(r, n).lstat().st_blocks * 512 for r, _, names in os.walk(path) for n in names)
