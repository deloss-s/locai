"""One MLX model in its own process. Jobs come as JSON lines on stdin, events go out as JSON lines on stdout."""

import copy
import json
import os
import queue
import sys
import threading

from .base import CONTEXT_FULL, MIN_P, NO_MEMORY, PROMPT_STEP, TOP_K, _NO_MEMORY

# Libraries may print. Only events belong on the real stdout.
events = os.fdopen(os.dup(1), "w", buffering=1)
os.dup2(2, 1)

jobs: queue.Queue[dict] = queue.Queue()
stop = threading.Event()


def emit(**event) -> None:
    events.write(json.dumps(event) + "\n")


def read_jobs() -> None:
    for line in sys.stdin:
        job = json.loads(line)
        if "stop" in job:
            stop.set()
        else:
            stop.clear()
            jobs.put(job)
    os._exit(0)  # the server is gone or wants the memory back


class Stopped(Exception):
    pass


class Failed(Exception):
    pass


def common_prefix(a: list[int], b: list[int]) -> int:
    n = min(len(a), len(b))
    return next((i for i in range(n) if a[i] != b[i]), n)


def main() -> None:
    threading.Thread(target=read_jobs, daemon=True).start()
    import mlx.core as mx
    from mlx_lm import load
    from mlx_lm.generate import generation_stream, make_text_state_machine, stream_generate, wired_limit
    from mlx_lm.models.cache import can_trim_prompt_cache, make_prompt_cache, trim_prompt_cache
    from mlx_lm.sample_utils import make_sampler

    mx.set_cache_limit(512 * 1024**2)
    model, tokenizer = load(sys.argv[1], tokenizer_config={"trust_remote_code": False})
    machine = make_text_state_machine(tokenizer)

    # What the model has already read: tokens and the cache made from them.
    tokens: list[int] = []
    cache = make_prompt_cache(model)
    # Some models cannot rewind. For them we keep a copy made at the end of the last question.
    saved: tuple[list[int], list] | None = None

    def render(messages: list[dict], **options) -> list[int]:
        return list(tokenizer.apply_chat_template(messages, **options))

    def prompts(messages: list[dict]) -> tuple[list[int], int]:
        """The prompt, and how much of it the next question will repeat."""
        try:
            full = render(messages, add_generation_prompt=True)
        except Exception:
            if messages[0]["role"] != "system" or len(messages) < 2:
                raise
            # The template has no system role: put the text before the first question.
            first = {**messages[1], "content": f"{messages[0]['content']}\n\n{messages[1]['content']}"}
            messages = [first, *messages[2:]]
            full = render(messages, add_generation_prompt=True)
        return full, common_prefix(full, render(messages, add_generation_prompt=False))

    def rewind(prompt: list[int]) -> int:
        """Keeps what can be reused of the cache. Returns how many prompt tokens it covers."""
        nonlocal cache, tokens
        limit = len(prompt) - 1  # the last token must be read again to get an answer
        read = getattr(cache[0], "offset", None)
        if isinstance(read, int) and read and can_trim_prompt_cache(cache):
            keep = min(common_prefix(tokens, prompt), read, limit)
            if trim_prompt_cache(cache, read - keep) == read - keep:
                return keep
        if saved and len(saved[0]) <= limit and prompt[: len(saved[0])] == saved[0]:
            cache = copy.deepcopy(saved[1])
            return len(saved[0])
        cache = make_prompt_cache(model)
        return 0

    def read_prompt(prompt: list[int], start: int, end: int) -> None:
        while start < end:
            if stop.is_set():
                raise Stopped
            step = min(PROMPT_STEP, end - start)
            with mx.stream(generation_stream):
                model(mx.array(prompt[start : start + step])[None], cache=cache)
                mx.eval([c.state for c in cache])
            mx.clear_cache()
            start += step
            tokens.extend(prompt[start - step : start])
            emit(progress=start / len(prompt))

    def answer(job: dict) -> None:
        nonlocal tokens, saved
        prompt, boundary = prompts(job["messages"])
        room = job["context"] - len(prompt)
        if room < 1:
            raise Failed(*CONTEXT_FULL)
        limit = min(room, job["max_tokens"] or room)
        start = rewind(prompt)
        tokens = prompt[:start]
        last = len(prompt) - 1
        with wired_limit(model, [generation_stream]):
            if not can_trim_prompt_cache(cache) and start < boundary <= last:
                saved = None  # frees the old copy first
                read_prompt(prompt, start, boundary)
                saved = (prompt[:boundary], copy.deepcopy(cache))
                start = boundary
            read_prompt(prompt, start, last)

            thinking = tokenizer.has_thinking and tokenizer.rfind_think_start(prompt) > tokenizer.rfind_think_end(
                prompt
            )
            state = machine.make_state("reasoning" if thinking else "normal")
            sampler = make_sampler(temp=job["temperature"], top_p=job["top_p"], min_p=MIN_P, top_k=TOP_K)
            stream = stream_generate(
                model, tokenizer, prompt[last:], max_tokens=limit, sampler=sampler, prompt_cache=cache
            )

            def show(name: str | None, text: str) -> None:
                if text:
                    emit(**{"thinking" if name == "reasoning" else "content": text})

            tokens.append(prompt[last])
            part = None
            try:
                for part in stream:
                    if part.finish_reason is None or part.finish_reason == "length":
                        tokens.append(part.token)
                    state, segments = machine.split(state, part.text)
                    for name, text in segments:
                        show(name, text)
                    if stop.is_set():
                        break
            finally:
                stream.close()
            state, rest, name = machine.flush(state)
            show(name, rest)
        reason = "stop"
        if part.finish_reason == "length":
            reason = "context" if limit == room else "length"
        emit(end=reason, tokens=part.generation_tokens, tokens_per_second=part.generation_tps)

    emit(ready=True)
    while True:
        job = jobs.get()
        try:
            answer(job)
        except Stopped:
            emit(end="stop", tokens=0, tokens_per_second=0)
        except Failed as e:
            emit(error=e.args[0], message=e.args[1])
        except Exception as e:
            if _NO_MEMORY.search(str(e)):
                emit(error=NO_MEMORY[0], message=NO_MEMORY[1])
                os._exit(1)
            emit(error="engine", message=str(e)[:300] or type(e).__name__)
            tokens, saved = [], None
            cache = make_prompt_cache(model)
        finally:
            mx.clear_cache()


if __name__ == "__main__":
    main()
