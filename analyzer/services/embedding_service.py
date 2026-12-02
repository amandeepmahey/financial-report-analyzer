"""
Local embedding service using Sentence Transformers.
Runs completely locally without external API keys.
"""

import logging
import threading
from typing import List, Optional

from django.conf import settings
import numpy as np

logger = logging.getLogger("analyzer")


class EmbeddingService:
    """Thread-safe wrapper around a local SentenceTransformer model."""

    def __init__(self, model_name: Optional[str] = None):
        self.model_name = model_name or settings.EMBEDDING_MODEL
        self._model = None
        self._lock = threading.Lock()

    def _load_model(self):
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from sentence_transformers import SentenceTransformer

                    logger.info("Loading local embedding model: %s", self.model_name)
                    self._model = SentenceTransformer(self.model_name)
        return self._model

    def get_dimension(self) -> int:
        model = self._load_model()
        return int(model.get_sentence_embedding_dimension())

    def embed_texts(self, texts: List[str]) -> np.ndarray:
        """Generate L2-normalized float32 embeddings for a list of strings."""
        if not texts:
            dim = self.get_dimension()
            return np.zeros((0, dim), dtype=np.float32)

        model = self._load_model()
        vectors = model.encode(
            texts,
            batch_size=32,
            show_progress_bar=False,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )
        return np.asarray(vectors, dtype=np.float32)

    def embed_query(self, query: str) -> np.ndarray:
        """Generate a normalized (1, D) float32 embedding for a single query."""
        return self.embed_texts([query])


_embedding_service_instance: Optional[EmbeddingService] = None
_instance_lock = threading.Lock()


def get_embedding_service() -> EmbeddingService:
    """Return a singleton EmbeddingService instance."""
    global _embedding_service_instance
    if _embedding_service_instance is None:
        with _instance_lock:
            if _embedding_service_instance is None:
                _embedding_service_instance = EmbeddingService()
    return _embedding_service_instance
