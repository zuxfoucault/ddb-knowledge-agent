"""Embedding model wrapper.

Uses fastembed's ONNX all-MiniLM-L6-v2 (384-dim) — the same model family as the Java
AllMiniLmL6V2EmbeddingModel, so vectors live in the same space as the existing
pgvector rows. The model is loaded lazily on first use.
"""
from __future__ import annotations

import logging
import threading

import numpy as np

log = logging.getLogger(__name__)

_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
DIMENSION = 384


class Embedder:
    def __init__(self, model_name: str = _MODEL_NAME):
        self._model_name = model_name
        self._model = None
        self._lock = threading.Lock()

    def _ensure(self):
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from fastembed import TextEmbedding

                    log.info("Loading embedding model %s ...", self._model_name)
                    self._model = TextEmbedding(model_name=self._model_name)
                    log.info("Embedding model ready")
        return self._model

    def embed_many(self, texts: list[str]) -> list[np.ndarray]:
        model = self._ensure()
        return [np.asarray(v, dtype=np.float32) for v in model.embed(texts)]

    def embed_one(self, text: str) -> np.ndarray:
        return self.embed_many([text])[0]
