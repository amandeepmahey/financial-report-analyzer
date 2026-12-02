"""
Persistent per-user FAISS vector storage using IndexIDMap2.

Directory layout per user:
vector_store/users/user_<id>/
    ├── index.faiss
    ├── metadata.json
    └── index_config.json
"""

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import threading
from typing import Any, Dict, List, Optional

from django.conf import settings
import faiss
import numpy as np

logger = logging.getLogger("analyzer")

_USER_LOCKS: Dict[int, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _get_user_lock(user_id: int) -> threading.RLock:
    with _LOCKS_GUARD:
        if user_id not in _USER_LOCKS:
            _USER_LOCKS[user_id] = threading.RLock()
        return _USER_LOCKS[user_id]


class UserVectorStore:
    """Manages persistent FAISS index and metadata for a single user."""

    def __init__(self, user_id: int, dimension: Optional[int] = None):
        self.user_id = int(user_id)
        self.base_dir = Path(settings.FAISS_INDEX_PATH) / f"user_{self.user_id}"
        self.index_file = self.base_dir / "index.faiss"
        self.metadata_file = self.base_dir / "metadata.json"
        self.config_file = self.base_dir / "index_config.json"
        self._dimension = dimension
        self._lock = _get_user_lock(self.user_id)
        self.index: Optional[faiss.IndexIDMap2] = None
        self.metadata: Dict[str, Any] = {}
        self.config: Dict[str, Any] = {}

    def _get_dimension(self) -> int:
        if self._dimension is not None:
            return self._dimension
        if self.config.get("dimension"):
            self._dimension = int(self.config["dimension"])
            return self._dimension
        from analyzer.services.embedding_service import get_embedding_service

        self._dimension = get_embedding_service().get_dimension()
        return self._dimension

    def create_index(self) -> None:
        """Initialize a fresh empty FAISS IndexIDMap2 and metadata."""
        with self._lock:
            self.base_dir.mkdir(parents=True, exist_ok=True)
            dim = self._get_dimension()
            base_index = faiss.IndexFlatIP(dim)
            self.index = faiss.IndexIDMap2(base_index)
            self.metadata = {
                "next_vector_id": 1,
                "vectors": {},
                "doc_to_vectors": {},
            }
            self.config = {
                "user_id": self.user_id,
                "embedding_model": settings.EMBEDDING_MODEL,
                "dimension": dim,
                "metric": "cosine_ip",
                "index_type": "IndexIDMap2(IndexFlatIP)",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            self.save_index()

    def load_index(self) -> None:
        """
        Load existing FAISS index and metadata from disk.
        Creates a new index if none exists, or rebuilds from DB if corrupted.
        """
        with self._lock:
            if not self.index_file.exists() or not self.metadata_file.exists():
                if self._has_indexed_db_chunks():
                    logger.warning(
                        "Missing FAISS files for user_id=%s; rebuilding from DB.",
                        self.user_id,
                    )
                    self.rebuild_from_db()
                else:
                    self.create_index()
                return

            try:
                loaded_index = faiss.read_index(str(self.index_file))
                with self.metadata_file.open("r", encoding="utf-8") as f:
                    loaded_meta = json.load(f)
                loaded_cfg = {}
                if self.config_file.exists():
                    with self.config_file.open("r", encoding="utf-8") as f:
                        loaded_cfg = json.load(f)

                if not isinstance(loaded_meta, dict) or "vectors" not in loaded_meta:
                    raise ValueError("Invalid metadata.json structure.")

                self.index = loaded_index
                self.metadata = loaded_meta
                self.metadata.setdefault("next_vector_id", 1)
                self.metadata.setdefault("vectors", {})
                self.metadata.setdefault("doc_to_vectors", {})
                self.config = loaded_cfg
                if self.config.get("dimension"):
                    self._dimension = int(self.config["dimension"])
            except Exception as exc:
                logger.exception(
                    "Corrupted FAISS index for user_id=%s (%s). Rebuilding.",
                    self.user_id,
                    exc,
                )
                if self._has_indexed_db_chunks():
                    self.rebuild_from_db()
                else:
                    self.create_index()

    def _has_indexed_db_chunks(self) -> bool:
        from analyzer.models import DocumentChunk

        return DocumentChunk.objects.filter(user_id=self.user_id).exists()

    def rebuild_from_db(self) -> None:
        """Rebuild user's FAISS index from persisted DocumentChunk rows."""
        from analyzer.models import Document, DocumentChunk
        from analyzer.services.embedding_service import get_embedding_service

        with self._lock:
            self.create_index()
            chunks = list(
                DocumentChunk.objects.filter(
                    user_id=self.user_id,
                    document__processing_status=Document.STATUS_INDEXED,
                )
                .select_related("document")
                .order_by("document_id", "chunk_index")
            )
            if not chunks:
                return

            embedding_service = get_embedding_service()
            texts = [c.content for c in chunks]
            embeddings = embedding_service.embed_texts(texts)
            ids = np.array([c.vector_id for c in chunks], dtype=np.int64)
            self.index.add_with_ids(embeddings, ids)

            max_vid = max(c.vector_id for c in chunks)
            self.metadata["next_vector_id"] = int(max_vid) + 1
            for c in chunks:
                vid_str = str(c.vector_id)
                doc_str = str(c.document_id)
                self.metadata["vectors"][vid_str] = {
                    "document_id": c.document_id,
                    "document_name": c.document.original_name,
                    "chunk_index": c.chunk_index,
                    "page_number": c.page_number,
                    "section_title": c.section_title,
                }
                self.metadata["doc_to_vectors"].setdefault(doc_str, []).append(
                    int(c.vector_id)
                )

            self.save_index()
            logger.info(
                "Rebuilt FAISS index for user_id=%s with %s vectors.",
                self.user_id,
                len(chunks),
            )

    def save_index(self) -> None:
        """Atomically persist FAISS index, metadata, and config to disk."""
        with self._lock:
            if self.index is None:
                return
            self.base_dir.mkdir(parents=True, exist_ok=True)
            self.config["updated_at"] = datetime.now(timezone.utc).isoformat()
            self.config["total_vectors"] = int(self.index.ntotal)

            tmp_index = self.base_dir / "index.faiss.tmp"
            tmp_meta = self.base_dir / "metadata.json.tmp"
            tmp_cfg = self.base_dir / "index_config.json.tmp"

            faiss.write_index(self.index, str(tmp_index))
            with tmp_meta.open("w", encoding="utf-8") as f:
                json.dump(self.metadata, f, indent=2)
            with tmp_cfg.open("w", encoding="utf-8") as f:
                json.dump(self.config, f, indent=2)

            os.replace(tmp_index, self.index_file)
            os.replace(tmp_meta, self.metadata_file)
            os.replace(tmp_cfg, self.config_file)

    def _ensure_loaded(self) -> None:
        if self.index is None:
            self.load_index()

    def add_document_embeddings(
        self,
        document_id: int,
        embeddings: np.ndarray,
        chunk_metadata: List[Dict[str, Any]],
    ) -> List[int]:
        """Add embeddings for a document, assign stable vector IDs, and persist."""
        with self._lock:
            self._ensure_loaded()
            if embeddings.shape[0] != len(chunk_metadata):
                raise ValueError("Embeddings count must match chunk metadata count.")
            if embeddings.shape[0] == 0:
                return []

            start_id = int(self.metadata.get("next_vector_id", 1))
            assigned_ids = list(range(start_id, start_id + len(chunk_metadata)))
            id_array = np.array(assigned_ids, dtype=np.int64)

            self.index.add_with_ids(np.asarray(embeddings, dtype=np.float32), id_array)
            self.metadata["next_vector_id"] = start_id + len(chunk_metadata)

            doc_key = str(document_id)
            doc_vectors = self.metadata["doc_to_vectors"].setdefault(doc_key, [])
            for vid, meta in zip(assigned_ids, chunk_metadata):
                self.metadata["vectors"][str(vid)] = meta
                doc_vectors.append(vid)

            self.save_index()
            return assigned_ids

    def delete_document_vectors(self, document_id: int) -> int:
        """Remove all vectors belonging to document_id and persist to disk."""
        with self._lock:
            self._ensure_loaded()
            doc_key = str(document_id)
            vector_ids = self.metadata.get("doc_to_vectors", {}).pop(doc_key, [])
            if not vector_ids:
                return 0

            id_array = np.array(vector_ids, dtype=np.int64)
            selector = faiss.IDSelectorArray(len(id_array), faiss.swig_ptr(id_array))
            removed_count = int(self.index.remove_ids(selector))

            for vid in vector_ids:
                self.metadata["vectors"].pop(str(vid), None)

            self.save_index()
            logger.info(
                "Removed %s vectors for document_id=%s (user_id=%s).",
                removed_count,
                document_id,
                self.user_id,
            )
            return removed_count

    def update_document_vectors(
        self,
        document_id: int,
        embeddings: np.ndarray,
        chunk_metadata: List[Dict[str, Any]],
    ) -> List[int]:
        """Replace existing vectors for a document and persist."""
        with self._lock:
            self._ensure_loaded()
            self.delete_document_vectors(document_id)
            return self.add_document_embeddings(document_id, embeddings, chunk_metadata)

    def search(
        self,
        query_embedding: np.ndarray,
        top_k: int = 5,
        document_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """
        Search user's FAISS index for top_k most similar chunks.
        Optionally filter results to a specific document_id.
        """
        with self._lock:
            self._ensure_loaded()
            if self.index is None or self.index.ntotal == 0:
                return []

            query_vec = np.asarray(query_embedding, dtype=np.float32)
            if query_vec.ndim == 1:
                query_vec = query_vec.reshape(1, -1)

            total = int(self.index.ntotal)
            fetch_k = min(total, max(top_k * 6, 30) if document_id else top_k)

            scores, indices = self.index.search(query_vec, fetch_k)
            results: List[Dict[str, Any]] = []

            for score, vid in zip(scores[0], indices[0]):
                if vid == -1:
                    continue
                meta = self.metadata.get("vectors", {}).get(str(int(vid)))
                if not meta:
                    continue
                if document_id is not None and int(meta.get("document_id", -1)) != int(
                    document_id
                ):
                    continue
                results.append(
                    {
                        "vector_id": int(vid),
                        "score": float(score),
                        **meta,
                    }
                )
                if len(results) >= top_k:
                    break

            return results
