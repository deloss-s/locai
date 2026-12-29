"""Memory budget for models, what a model needs, and its label. All values are bytes."""

GIB = 1024**3
SYSTEM_RESERVE = 6 * GIB
COMFORTABLE_SHARE = 0.75
DEFAULT_CONTEXT = 8192

# Used when a text model does not describe its layers: about what a dense 14B model needs.
UNKNOWN_CACHE_PER_TOKEN = 128 * 1024
# Room for denoising and image decoding at 1024x1024.
IMAGE_RESERVE = 5_000_000_000

RECOMMENDED = "Recommended"
FITS = "Fits"
TIGHT = "Tight"
WONT_FIT = "Won’t fit"
UNSUPPORTED = "Unsupported"


def memory_budget(total_memory: int, gpu_limit: int | None) -> int:
    """The smaller of the macOS GPU limit and total memory minus the system reserve."""
    available = max(0, total_memory - SYSTEM_RESERVE)
    if gpu_limit is None or gpu_limit <= 0:
        return available
    return min(available, gpu_limit)


def context_cache(cache: list | None, context: int) -> int:
    """`cache` lists layer groups as [layers, bytes per token, window or None]. None means unknown."""
    if cache is None:
        return UNKNOWN_CACHE_PER_TOKEN * context
    return sum(layers * per_token * min(context, window or context) for layers, per_token, window in cache)


def text_need(weights: int, cache: list | None, context: int = DEFAULT_CONTEXT) -> int:
    return weights + context_cache(cache, context)


def larger_image(pixels: int) -> int:
    """What an image above 1024x1024 takes on top."""
    return int(max(0, pixels / 1024**2 - 1) * IMAGE_RESERVE)


def image_need(text_encoder: int, rest: int) -> int:
    """The text encoder is freed before the image model runs, so the two are never loaded together."""
    return max(text_encoder, rest + IMAGE_RESERVE)


def label_for(need: int, budget: int, in_catalog: bool, supported: bool = True) -> str:
    if not supported:
        return UNSUPPORTED
    if need > budget:
        return WONT_FIT
    if need > budget * COMFORTABLE_SHARE:
        return TIGHT
    return RECOMMENDED if in_catalog else FITS
