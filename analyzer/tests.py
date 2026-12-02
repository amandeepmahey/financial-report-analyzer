from pathlib import Path
import tempfile

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
import numpy as np

from analyzer.models import ChatSession, Document
from analyzer.services.document_processor import DocumentProcessor
from analyzer.services.vector_store import UserVectorStore


class DocumentProcessorTests(TestCase):
    def test_clean_and_chunk_text(self):
        processor = DocumentProcessor(chunk_size=40, chunk_overlap=10)
        raw = "Revenue   grew   by 15%.\r\n\r\n\r\nOperating   income was $120M. " * 10
        cleaned = processor.clean_text(raw)
        self.assertNotIn("\r", cleaned)

        from analyzer.services.document_processor import ExtractedSection

        chunks = processor.chunk_sections([ExtractedSection(text=cleaned, page_number=1)])
        self.assertGreater(len(chunks), 1)
        self.assertEqual(chunks[0].page_number, 1)


class PersistentVectorStoreTests(TestCase):
    def test_create_add_reload_search_and_delete(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with override_settings(FAISS_INDEX_PATH=Path(tmpdir)):
                user = User.objects.create_user(username="alice", password="StrongPassword123!")
                store = UserVectorStore(user_id=user.id, dimension=4)
                store.create_index()

                emb = np.array(
                    [
                        [1.0, 0.0, 0.0, 0.0],
                        [0.0, 1.0, 0.0, 0.0],
                    ],
                    dtype=np.float32,
                )
                meta = [
                    {"document_id": 10, "document_name": "q1.pdf", "chunk_index": 0, "page_number": 1, "section_title": "P1"},
                    {"document_id": 10, "document_name": "q1.pdf", "chunk_index": 1, "page_number": 2, "section_title": "P2"},
                ]
                vids = store.add_document_embeddings(10, emb, meta)
                self.assertEqual(len(vids), 2)

                # Simulate server restart by instantiating a fresh UserVectorStore
                reloaded = UserVectorStore(user_id=user.id, dimension=4)
                reloaded.load_index()
                results = reloaded.search(np.array([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32), top_k=2)
                self.assertEqual(len(results), 2)
                self.assertEqual(results[0]["document_id"], 10)

                removed = reloaded.delete_document_vectors(10)
                self.assertEqual(removed, 2)
                self.assertEqual(reloaded.search(np.array([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32), top_k=2), [])
