"""Text and image engines. The rest of the server only knows `create` and the commands of `Engine`."""

from .base import Engine, EngineError, ImageParams, Model, Params
from .llama import LlamaEngine
from .mflux import MfluxEngine
from .mlx import MlxEngine

ENGINES: dict[str, type[Engine]] = {"GGUF": LlamaEngine, "MLX": MlxEngine, "mflux": MfluxEngine}


def create(model: Model) -> Engine:
    engine = ENGINES.get(model.format)
    if engine is None:
        raise EngineError("unsupported", f"No engine can run {model.format} models")
    return engine(model)


__all__ = ["Engine", "EngineError", "ImageParams", "Model", "Params", "create"]
