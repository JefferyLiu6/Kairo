"""Records every model call in the ops store: which model, how long, how many tokens, whether it failed.

Attached to each model `build_llm` makes, so every path that calls a model is counted without
knowing about it. It reads the reply's token counts and nothing else: no prompt and no text.
"""
from __future__ import annotations

import threading
import time
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler

from kairo.storage import ops_store


def _tokens(response: Any) -> tuple[int, int]:
    """Input and output tokens of a finished call, wherever the provider's client put them."""
    for generations in getattr(response, "generations", None) or []:
        for generation in generations:
            usage = getattr(getattr(generation, "message", None), "usage_metadata", None)
            if usage:
                return int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
    output = getattr(response, "llm_output", None) or {}
    usage = output.get("token_usage") or output.get("usage") or {}
    return (int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0),
            int(usage.get("completion_tokens") or usage.get("output_tokens") or 0))


class ModelCallRecorder(BaseCallbackHandler):
    def __init__(self, model: str) -> None:
        self.model = model
        self._started: dict[UUID, float] = {}
        self._lock = threading.Lock()

    def _begin(self, run_id: UUID) -> None:
        with self._lock:
            self._started[run_id] = time.perf_counter()

    def _took(self, run_id: UUID) -> float:
        with self._lock:
            started = self._started.pop(run_id, None)
        return 0.0 if started is None else (time.perf_counter() - started) * 1000

    def on_chat_model_start(self, serialized: Any, messages: Any, *, run_id: UUID, **kwargs: Any) -> None:
        self._begin(run_id)

    def on_llm_start(self, serialized: Any, prompts: Any, *, run_id: UUID, **kwargs: Any) -> None:
        self._begin(run_id)

    def on_llm_end(self, response: Any, *, run_id: UUID, **kwargs: Any) -> None:
        input_tokens, output_tokens = _tokens(response)
        ops_store.record_model_call(self.model, ok=True, ms=self._took(run_id),
                                    input_tokens=input_tokens, output_tokens=output_tokens)

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        ops_store.record_model_call(self.model, ok=False, ms=self._took(run_id))
