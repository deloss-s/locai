"""One image in its own process. Runs the mflux command made for the model and reports its steps as JSON lines."""

import importlib
import json
import os
import sys
import threading
from pathlib import Path

from .base import _NO_MEMORY, NO_MEMORY

# mflux prints a lot. Only events belong on the real stdout.
events = os.fdopen(os.dup(1), "w", buffering=1)
os.dup2(2, 1)


def emit(**event) -> None:
    events.write(json.dumps(event) + "\n")


def exit_with_server() -> None:
    sys.stdin.read()
    os._exit(0)  # the server is gone or wants the memory back


class Printed:
    """Keeps the last line: mflux prints why it stopped instead of raising it."""

    last = ""

    def write(self, text: str) -> int:
        self.last = text.strip() or self.last
        return sys.stderr.write(text)

    def flush(self) -> None:
        sys.stderr.flush()

    def isatty(self) -> bool:
        return False


class Steps:
    def call_before_loop(self, latents, config, **_) -> None:
        self.total = config.num_inference_steps - config.init_time_step
        emit(step=0, steps=self.total)
        self.done = 0

    def call_in_loop(self, latents, **_) -> None:
        import mlx.core as mx

        mx.eval(latents)  # mflux calls this before the step is really computed
        self.done += 1
        emit(step=self.done, steps=self.total)

    def call_after_loop(self, **_) -> None:
        emit(finishing=True)


def arguments(job: dict, output: Path) -> list[str]:
    prompt = job["prompt"] if job["prompt"] != "-" else "- "  # a single dash means "read the keyboard"
    given = {
        "model": job["model"], "base-model": job["base"], "prompt": prompt, "negative-prompt": job["negative_prompt"],
        "width": job["width"], "height": job["height"], "steps": job["steps"], "guidance": job["guidance"],
        "seed": job["seed"], "output": output,
    }  # fmt: skip
    found = [f"--{name}={value}" for name, value in given.items() if value not in (None, "")]
    for lora in job["loras"]:
        found += ["--lora", lora["path"], str(lora["strength"])]
    if job["loras"] and job["compressed"]:
        found.append("--no-bake-lora")  # merging into compressed weights loses a part of the LoRA
    return [*found, "--low-ram", "--no-metadata"]


def main() -> None:
    job = json.loads(sys.stdin.readline())
    threading.Thread(target=exit_with_server, daemon=True).start()
    output = Path(job["output"])
    os.environ["MFLUX_CACHE_DIR"] = str(output.parent / "cache")
    printed = sys.stdout = Printed()

    from mflux.callbacks.callback_manager import CallbackManager

    register = CallbackManager.register_callbacks

    def register_with_steps(*args, **named):
        saver = register(*args, **named)
        (named.get("model") or args[1]).callbacks.register(Steps())
        emit(loaded=True)
        return saver

    CallbackManager.register_callbacks = staticmethod(register_with_steps)
    raw = output.with_suffix(".raw.png")
    sys.argv = ["mflux", *arguments(job, raw)]
    try:
        importlib.import_module(job["module"]).main()
        if not raw.exists():
            emit(error="engine", message=printed.last[-300:] or "mflux did not make an image")
            return
        from PIL import Image
        from PIL.PngImagePlugin import PngInfo

        info = PngInfo()
        info.add_itxt("parameters", json.dumps(job["about"], ensure_ascii=False))
        with Image.open(raw) as image:
            image.save(output, pnginfo=info)
        emit(end="stop")
    except Exception as e:
        text = str(e) or type(e).__name__
        if _NO_MEMORY.search(text):
            emit(error=NO_MEMORY[0], message=NO_MEMORY[1])
        else:
            emit(error="engine", message=text[:400])
    finally:
        raw.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
    os._exit(0)
