"""Text engines. The rest of the server only knows `create` and the commands of `Engine`."""

from .base import Engine, EngineError, Model, Params
from .llama import LlamaEngine
from .mlx import MlxEngine

ENGINES: dict[str, type[Engine]] = {"GGUF": LlamaEngine, "MLX": MlxEngine}


def create(model: Model) -> Engine:
    engine = ENGINES.get(model.format)
    if engine is None:
        raise EngineError("unsupported", f"No engine can chat with {model.format} models yet")
    return engine(model)


__all__ = ["Engine", "EngineError", "Model", "Params", "create"]
