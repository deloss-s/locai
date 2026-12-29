"""Labels and the suggested variant for models that are not downloaded yet."""

from dataclasses import replace

from .budget import DEFAULT_CONTEXT, FITS, label_for
from .variants import Variant


def judge(variant: Variant, budget: int, in_catalog: bool) -> dict:
    need = variant.need(DEFAULT_CONTEXT)
    return {
        "file": variant.file,
        "kind": variant.kind,
        "format": variant.format,
        "quant": variant.quant,
        "size_bytes": variant.size_bytes,
        "need_bytes": need if variant.supported else None,
        "measured": variant.peak_bytes is not None,
        "context_length": variant.context_length,
        "base": variant.base,
        "label": label_for(need, budget, in_catalog, variant.supported),
        "reason": variant.reason,
    }


def suggest(variants: list[Variant], budget: int) -> int | None:
    """Index of the best quality that fits comfortably, else of the least demanding one."""
    usable = [i for i, v in enumerate(variants) if v.supported]
    if not usable:
        return 0 if variants else None

    def need(i: int) -> int:
        return variants[i].need(DEFAULT_CONTEXT)

    comfortable = [i for i in usable if label_for(need(i), budget, False) == FITS]
    if comfortable:
        return max(
            comfortable, key=lambda i: (variants[i].bits or 0, variants[i].format == "MLX", variants[i].weights_bytes)
        )
    return min(usable, key=need)


def from_catalog(saved: dict) -> Variant:
    return replace(Variant(None, "", "", "", None, [], 0, 0), **{k: saved[k] for k in Variant.__dataclass_fields__})
