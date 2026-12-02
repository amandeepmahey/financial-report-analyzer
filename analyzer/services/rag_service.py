"""
Retrieval-Augmented Generation (RAG) orchestration service.
"""

from dataclasses import dataclass
import logging
from typing import Any, Dict, List, Optional

from django.conf import settings
from django.db import transaction

from analyzer.models import ChatMessage, ChatSession, Document, DocumentChunk
from analyzer.services.embedding_service import get_embedding_service
from analyzer.services.gemini_service import GeminiService
from analyzer.services.vector_store import UserVectorStore

logger = logging.getLogger("analyzer")

INSUFFICIENT_INFO_RESPONSE = (
    "I couldn't find sufficient information in your uploaded documents "
    "to answer this question accurately."
)


@dataclass
class RAGResult:
    """Result returned by the RAG pipeline."""

    user_message: ChatMessage
    assistant_message: ChatMessage
    sources: List[Dict[str, Any]]
    session_title: str


class RAGService:
    """Coordinates query embedding, FAISS retrieval, Gemini generation, and persistence."""

    def __init__(
        self,
        top_k: Optional[int] = None,
        history_limit: Optional[int] = None,
    ):
        self.top_k = top_k or settings.RAG_TOP_K
        self.history_limit = (
            history_limit if history_limit is not None else settings.CHAT_HISTORY_LIMIT
        )

    def answer_question(
        self,
        user,
        session: ChatSession,
        question: str,
        document_id: Optional[int] = None,
    ) -> RAGResult:
        """Execute the full RAG workflow and persist the conversation turn."""
        clean_question = (question or "").strip()
        if not clean_question:
            raise ValueError("Question cannot be empty.")

        # Validate optional document filter belongs to the user
        target_doc: Optional[Document] = None
        if document_id is not None:
            target_doc = Document.objects.filter(
                id=document_id,
                user=user,
                processing_status=Document.STATUS_INDEXED,
            ).first()
            if target_doc is None:
                raise ValueError("Selected document was not found or is not indexed.")

        # Gather recent conversation history BEFORE saving the new user message
        recent_messages = list(
            session.messages.order_by("-created_at")[: self.history_limit]
        )
        recent_messages.reverse()
        history_payload = [
            {"role": m.role, "content": m.content}
            for m in recent_messages
            if m.role in (ChatMessage.ROLE_USER, ChatMessage.ROLE_ASSISTANT)
        ]

        # 1. Embed the question locally
        embedding_service = get_embedding_service()
        query_vec = embedding_service.embed_query(clean_question)

        # 2. Search user's isolated persistent FAISS index
        vector_store = UserVectorStore(user_id=user.id)
        matches = vector_store.search(
            query_embedding=query_vec,
            top_k=self.top_k,
            document_id=target_doc.id if target_doc else None,
        )

        # 3. Hydrate chunk text from DB (strictly scoped to user)
        sources: List[Dict[str, Any]] = []
        context_blocks: List[str] = []

        if matches:
            vector_ids = [m["vector_id"] for m in matches]
            chunk_map = {
                c.vector_id: c
                for c in DocumentChunk.objects.filter(
                    user=user, vector_id__in=vector_ids
                ).select_related("document")
            }

            for rank, match in enumerate(matches, start=1):
                chunk = chunk_map.get(match["vector_id"])
                if not chunk:
                    continue
                doc_name = chunk.document.original_name
                page_str = f"Page {chunk.page_number}" if chunk.page_number else "N/A"
                section_str = chunk.section_title or f"Chunk {chunk.chunk_index + 1}"

                sources.append(
                    {
                        "document_id": chunk.document_id,
                        "document_name": doc_name,
                        "page_number": chunk.page_number,
                        "section_title": section_str,
                        "chunk_index": chunk.chunk_index,
                        "score": round(float(match["score"]), 4),
                        "excerpt": chunk.content[:240]
                        + ("..." if len(chunk.content) > 240 else ""),
                    }
                )
                context_blocks.append(
                    f"[Source {rank} | Document: {doc_name} | Page: {page_str} | Section: {section_str}]\n"
                    f"{chunk.content}"
                )

        # 4. Generate answer with Gemini (or return safe fallback if no chunks)
        if not context_blocks:
            answer_text = INSUFFICIENT_INFO_RESPONSE
        else:
            retrieved_context = "\n\n---\n\n".join(context_blocks)
            gemini = GeminiService()
            answer_text = gemini.generate_answer(
                question=clean_question,
                retrieved_context=retrieved_context,
                conversation_history=history_payload,
            )

        # 5. Persist user & assistant messages atomically
        with transaction.atomic():
            user_msg = ChatMessage.objects.create(
                session=session,
                role=ChatMessage.ROLE_USER,
                content=clean_question,
            )
            assistant_msg = ChatMessage.objects.create(
                session=session,
                role=ChatMessage.ROLE_ASSISTANT,
                content=answer_text,
                retrieved_sources=sources,
            )
            if session.title == "New Chat" and len(clean_question) > 0:
                session.title = clean_question[:60].strip()
                session.save(update_fields=["title", "updated_at"])
            else:
                session.save(update_fields=["updated_at"])

        return RAGResult(
            user_message=user_msg,
            assistant_message=assistant_msg,
            sources=sources,
            session_title=session.title,
        )
