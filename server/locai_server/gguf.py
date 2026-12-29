"""Reads the metadata at the start of a GGUF file. Works on a partial file: stops where the data ends."""

import struct

_SCALARS = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
_STRING, _ARRAY = 8, 9
HEADER_BYTES = 128 * 1024  # the model description comes before the long tokenizer lists


class _End(Exception):
    pass


class _Reader:
    def __init__(self, data: bytes):
        self.data, self.at = data, 0

    def take(self, size: int) -> bytes:
        if size > len(self.data) - self.at:
            raise _End
        self.at += size
        return self.data[self.at - size : self.at]

    def scalar(self, kind: int):
        code = "<" + _SCALARS[kind]
        return struct.unpack(code, self.take(struct.calcsize(code)))[0]

    def string(self) -> str:
        return self.take(self.scalar(10)).decode("utf-8", "replace")

    def value(self, kind: int):
        if kind == _STRING:
            return self.string()
        if kind == _ARRAY:
            item, count = self.scalar(4), self.scalar(10)
            if item in _SCALARS:
                code = _SCALARS[item]
                raw = self.take(count * struct.calcsize("<" + code))
                return list(struct.unpack(f"<{count}{code}", raw))
            return [self.value(item) for _ in range(count)]
        return self.scalar(kind)


def read_metadata(data: bytes) -> dict:
    """Raises ValueError when this is not a GGUF file."""
    reader = _Reader(data)
    try:
        if reader.take(4) != b"GGUF":
            raise ValueError("Not a GGUF file")
        version = reader.scalar(4)
        if version not in (2, 3):
            raise ValueError(f"GGUF version {version} is not supported")
        reader.scalar(10)  # tensors
        count = reader.scalar(10)
    except _End:
        raise ValueError("The GGUF file is cut short") from None
    found = {}
    try:
        for _ in range(count):
            key = reader.string()
            kind = reader.scalar(4)
            if kind not in _SCALARS and kind not in (_STRING, _ARRAY):
                break
            found[key] = reader.value(kind)
    except (_End, KeyError, RecursionError):
        pass
    return found


def cache_layout(meta: dict) -> list | None:
    """Layer groups for budget.context_cache, or None when the file does not say enough."""
    arch = meta.get("general.architecture")

    def get(name):
        return meta.get(f"{arch}.{name}")

    layers, heads = get("block_count"), get("attention.head_count")
    if not isinstance(layers, int) or not heads or layers > 10_000:
        return None

    def per_layer(value, default=None):
        value = default if value is None else value
        return value if isinstance(value, list) else [value] * layers

    heads = per_layer(heads)
    kv_heads = per_layer(get("attention.head_count_kv"), heads)
    if len(heads) < layers or len(kv_heads) < layers or not max(heads):
        return None
    head = (get("embedding_length") or 0) // max(heads)
    key, value = get("attention.key_length") or head, get("attention.value_length") or head
    if not key or not value:
        return None
    window, pattern = get("attention.sliding_window"), get("attention.sliding_window_pattern")
    key_swa, value_swa = get("attention.key_length_swa") or key, get("attention.value_length_swa") or value
    shared = get("attention.shared_kv_layers") or 0  # the last layers reuse an earlier cache
    interval = get("full_attention_interval")  # hybrid models: every Nth layer keeps a cache, the rest do not grow

    groups: dict[tuple, int] = {}
    for i in range(layers - shared):
        if isinstance(interval, int) and interval > 1 and (i + 1) % interval:
            continue
        slides = False
        if window:
            if isinstance(pattern, list) and i < len(pattern):
                slides = bool(pattern[i])
            elif isinstance(pattern, int) and pattern > 1:
                slides = (i + 1) % pattern != 0
        size = key_swa + value_swa if slides else key + value
        per_token = 2 * kv_heads[i] * size  # 16-bit values
        if per_token:
            group = (per_token, window if slides else None)
            groups[group] = groups.get(group, 0) + 1
    return [[count, per_token, limit] for (per_token, limit), count in groups.items()]
