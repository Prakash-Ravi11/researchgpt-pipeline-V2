"""Cross-encoder reranker for sections_rerank_v1 (BAAI/bge-reranker-v2-m3, pinned).

Loaded on first use and released after each paper's retrieval, like the BGE-M3
encoder, so its memory is free while Ollama runs Qwen. The model must already
be in the Hugging Face cache unless RGPT_ALLOW_MODEL_DOWNLOAD=1.
"""
from __future__ import annotations

import os
import threading

MODEL = "BAAI/bge-reranker-v2-m3"
MODEL_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"


class CrossEncoderReranker:
    """``predict(pairs) -> scores`` over (query, passage) pairs; higher is more relevant."""

    signature = f"{MODEL}@{MODEL_REVISION}"

    def __init__(self, device: str = "cpu", local_only: bool = True, batch_size: int = 16, max_length: int = 512):
        self.device, self.local_only = device, local_only
        self.batch_size, self.max_length = batch_size, max_length
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._model is None:
                from sentence_transformers import CrossEncoder
                self._model = CrossEncoder(MODEL, revision=MODEL_REVISION, device=self.device,
                                           max_length=self.max_length, local_files_only=self.local_only)
            return self._model

    def predict(self, pairs):
        if not pairs:
            return []
        scores = self._load().predict([list(p) for p in pairs], batch_size=self.batch_size,
                                      show_progress_bar=False, convert_to_numpy=True)
        return [float(s) for s in scores]

    def release(self) -> None:
        with self._lock:
            self._model = None
        try:
            import gc
            gc.collect()
        except Exception:
            pass


_shared: CrossEncoderReranker | None = None
_shared_lock = threading.Lock()


def shared_reranker() -> CrossEncoderReranker:
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = CrossEncoderReranker(device=os.getenv("RGPT_RERANKER_DEVICE", "cpu"),
                                           local_only=os.getenv("RGPT_ALLOW_MODEL_DOWNLOAD", "0") != "1")
        return _shared
