"""What a Hugging Face config.json says about a text model."""

_NO_CACHE = {"linear_attention", "mamba", "mamba2", "recurrent", "ssm", "conv", "rwkv", "moe", "mlp"}


def cache_layout(config: dict) -> list | None:
    text = config.get("text_config") or config
    layers, heads = text.get("num_hidden_layers"), text.get("num_attention_heads")
    if not isinstance(layers, int) or not isinstance(heads, int) or not heads or layers > 10_000:
        return None
    kv_heads = text.get("num_key_value_heads") or heads
    head = text.get("head_dim") or (text.get("hidden_size") or 0) // heads
    if not isinstance(kv_heads, int) or not head:
        return None
    types = text.get("layer_types")
    if not isinstance(types, list) or len(types) != layers:
        types = ["full_attention"] * layers
    window = text.get("sliding_window")
    groups: dict[tuple, int] = {}
    shared = text.get("num_kv_shared_layers") or 0  # the last layers reuse an earlier cache
    for kind in types[: layers - shared]:
        if kind in _NO_CACHE:
            continue
        slides = kind == "sliding_attention" and window
        size = kv_heads * head
        if not slides and text.get("global_head_dim"):
            size = (text.get("num_global_key_value_heads") or kv_heads) * text["global_head_dim"]
        group = (4 * size, window if slides else None)  # keys and values, 16-bit
        groups[group] = groups.get(group, 0) + 1
    return [[count, per_token, limit] for (per_token, limit), count in groups.items()]


def context_length(config: dict) -> int | None:
    value = (config.get("text_config") or config).get("max_position_embeddings")
    return value if isinstance(value, int) else None


def bits(config: dict) -> int | None:
    quantization = config.get("quantization") or config.get("quantization_config") or {}
    value = quantization.get("bits")
    if isinstance(value, int):
        return value
    return None if quantization else 16
