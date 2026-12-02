"""
Document processing service for extracting, cleaning, and chunking financial documents.
Supports PDF, DOCX, XLSX, CSV, and TXT formats.
"""

from dataclasses import dataclass
import logging
from pathlib import Path
import re
from typing import List, Optional, Tuple

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger("analyzer")


@dataclass
class ExtractedSection:
    """Represents a raw extracted text unit with optional page/section metadata."""

    text: str
    page_number: Optional[int] = None
    section_title: str = ""


@dataclass
class ExtractedChunk:
    """Represents a normalized, chunked text unit ready for embedding."""

    chunk_index: int
    content: str
    page_number: Optional[int]
    section_title: str
    token_count: int


class DocumentProcessingError(Exception):
    """Raised when document validation or extraction fails."""


class DocumentProcessor:
    """Handles validation, text extraction, normalization, and chunking."""

    def __init__(
        self,
        chunk_size: Optional[int] = None,
        chunk_overlap: Optional[int] = None,
    ):
        self.chunk_size = chunk_size or settings.CHUNK_SIZE
        self.chunk_overlap = chunk_overlap if chunk_overlap is not None else settings.CHUNK_OVERLAP
        if self.chunk_overlap >= self.chunk_size:
            self.chunk_overlap = max(0, self.chunk_size // 4)

    @staticmethod
    def validate_file(uploaded_file) -> Tuple[str, int]:
        """Validate file extension and size. Returns (file_type, file_size)."""
        if not uploaded_file:
            raise DocumentProcessingError("No file was provided.")

        name = getattr(uploaded_file, "name", "") or ""
        ext = Path(name).suffix.lower().lstrip(".")
        if ext not in settings.ALLOWED_DOCUMENT_EXTENSIONS:
            allowed = ", ".join(sorted(settings.ALLOWED_DOCUMENT_EXTENSIONS)).upper()
            raise DocumentProcessingError(
                f"Unsupported file format '.{ext}'. Allowed formats: {allowed}."
            )

        size = getattr(uploaded_file, "size", 0) or 0
        if size <= 0:
            raise DocumentProcessingError("The uploaded file is empty.")
        if size > settings.MAX_UPLOAD_SIZE_BYTES:
            raise DocumentProcessingError(
                f"File exceeds the maximum allowed size of {settings.MAX_UPLOAD_SIZE_MB} MB."
            )
        return ext, size

    @staticmethod
    def clean_text(text: str) -> str:
        """Normalize whitespace, line breaks, and non-printable characters."""
        if not text:
            return ""
        text = text.replace("\x00", "")
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        # Collapse horizontal whitespace
        text = re.sub(r"[ \t\f\v]+", " ", text)
        # Collapse 3+ newlines into 2
        text = re.sub(r"\n{3,}", "\n\n", text)
        lines = [line.strip() for line in text.split("\n")]
        cleaned = "\n".join(lines).strip()
        return cleaned

    @staticmethod
    def estimate_tokens(text: str) -> int:
        """Approximate token count from word count (~1.3 tokens per word)."""
        words = text.split()
        return max(1, int(len(words) * 1.3)) if words else 0

    def extract_sections(self, file_path: Path, file_type: str) -> List[ExtractedSection]:
        """Extract raw text sections from the file based on its format."""
        extractors = {
            "pdf": self._extract_pdf,
            "docx": self._extract_docx,
            "xlsx": self._extract_xlsx,
            "csv": self._extract_csv,
            "txt": self._extract_txt,
        }
        extractor = extractors.get(file_type.lower())
        if not extractor:
            raise DocumentProcessingError(f"No extractor available for '{file_type}'.")

        sections = extractor(file_path)
        cleaned_sections: List[ExtractedSection] = []
        for sec in sections:
            cleaned = self.clean_text(sec.text)
            if cleaned:
                cleaned_sections.append(
                    ExtractedSection(
                        text=cleaned,
                        page_number=sec.page_number,
                        section_title=sec.section_title[:255] if sec.section_title else "",
                    )
                )

        if not cleaned_sections:
            raise DocumentProcessingError(
                "No readable text could be extracted from this document."
            )
        return cleaned_sections

    def _extract_pdf(self, file_path: Path) -> List[ExtractedSection]:
        import fitz  # PyMuPDF

        sections: List[ExtractedSection] = []
        with fitz.open(str(file_path)) as doc:
            for page_idx, page in enumerate(doc, start=1):
                text = page.get_text("text") or ""
                if text.strip():
                    sections.append(
                        ExtractedSection(
                            text=text,
                            page_number=page_idx,
                            section_title=f"Page {page_idx}",
                        )
                    )
        return sections

    def _extract_docx(self, file_path: Path) -> List[ExtractedSection]:
        import docx

        doc = docx.Document(str(file_path))
        sections: List[ExtractedSection] = []
        current_heading = "Document Body"
        buffer: List[str] = []

        for para in doc.paragraphs:
            text = para.text.strip()
            if not text:
                continue
            style_name = (para.style.name or "").lower() if para.style else ""
            if "heading" in style_name:
                if buffer:
                    sections.append(
                        ExtractedSection(
                            text="\n".join(buffer),
                            section_title=current_heading,
                        )
                    )
                    buffer = []
                current_heading = text[:255]
            else:
                buffer.append(text)

        if buffer:
            sections.append(
                ExtractedSection(text="\n".join(buffer), section_title=current_heading)
            )

        for idx, table in enumerate(doc.tables, start=1):
            rows_text: List[str] = []
            for row in table.rows:
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                if any(cells):
                    rows_text.append(" | ".join(cells))
            if rows_text:
                sections.append(
                    ExtractedSection(
                        text="\n".join(rows_text),
                        section_title=f"Table {idx}",
                    )
                )
        return sections

    def _extract_xlsx(self, file_path: Path) -> List[ExtractedSection]:
        import openpyxl

        wb = openpyxl.load_workbook(str(file_path), data_only=True, read_only=True)
        sections: List[ExtractedSection] = []
        try:
            for sheet in wb.worksheets:
                rows_text: List[str] = []
                headers: List[str] = []
                for row_idx, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                    values = [
                        str(cell).strip() if cell is not None else "" for cell in row
                    ]
                    if not any(values):
                        continue
                    if row_idx == 1:
                        headers = values
                        rows_text.append("Columns: " + " | ".join(v for v in values if v))
                    else:
                        if headers and len(headers) == len(values):
                            pairs = [
                                f"{h}: {v}"
                                for h, v in zip(headers, values)
                                if h or v
                            ]
                            rows_text.append(" | ".join(pairs))
                        else:
                            rows_text.append(" | ".join(v for v in values if v))
                if rows_text:
                    sections.append(
                        ExtractedSection(
                            text="\n".join(rows_text),
                            section_title=f"Sheet: {sheet.title}",
                        )
                    )
        finally:
            wb.close()
        return sections

    def _extract_csv(self, file_path: Path) -> List[ExtractedSection]:
        import pandas as pd

        df = None
        for encoding in ("utf-8", "utf-8-sig", "latin-1"):
            try:
                df = pd.read_csv(str(file_path), encoding=encoding)
                break
            except UnicodeDecodeError:
                continue
        if df is None:
            raise DocumentProcessingError("Unable to decode CSV file encoding.")

        if df.empty:
            return []

        df = df.fillna("")
        columns = [str(c).strip() for c in df.columns]
        lines = ["Columns: " + " | ".join(columns)]
        for idx, row in df.iterrows():
            pairs = [
                f"{col}: {str(row[col]).strip()}"
                for col in df.columns
                if str(row[col]).strip() != ""
            ]
            if pairs:
                lines.append(f"Row {idx + 1}: " + " | ".join(pairs))

        return [
            ExtractedSection(
                text="\n".join(lines),
                section_title="CSV Data",
            )
        ]

    def _extract_txt(self, file_path: Path) -> List[ExtractedSection]:
        for encoding in ("utf-8", "utf-8-sig", "latin-1"):
            try:
                text = file_path.read_text(encoding=encoding)
                return [ExtractedSection(text=text, section_title="Text Document")]
            except UnicodeDecodeError:
                continue
        raise DocumentProcessingError("Unable to decode text file encoding.")

    def chunk_sections(self, sections: List[ExtractedSection]) -> List[ExtractedChunk]:
        """Split extracted sections into overlapping token-sized chunks."""
        # Convert token budgets to approximate word budgets (1 word ~ 1.3 tokens)
        max_words = max(20, int(self.chunk_size / 1.3))
        overlap_words = min(max_words - 1, max(0, int(self.chunk_overlap / 1.3)))
        step = max(1, max_words - overlap_words)

        chunks: List[ExtractedChunk] = []
        chunk_index = 0

        for sec in sections:
            words = sec.text.split()
            if not words:
                continue

            if len(words) <= max_words:
                chunks.append(
                    ExtractedChunk(
                        chunk_index=chunk_index,
                        content=sec.text,
                        page_number=sec.page_number,
                        section_title=sec.section_title,
                        token_count=self.estimate_tokens(sec.text),
                    )
                )
                chunk_index += 1
                continue

            start = 0
            while start < len(words):
                end = min(len(words), start + max_words)
                chunk_text = " ".join(words[start:end])
                chunks.append(
                    ExtractedChunk(
                        chunk_index=chunk_index,
                        content=chunk_text,
                        page_number=sec.page_number,
                        section_title=sec.section_title,
                        token_count=self.estimate_tokens(chunk_text),
                    )
                )
                chunk_index += 1
                if end >= len(words):
                    break
                start += step

        return chunks


def process_and_index_document(document) -> None:
    """
    Full synchronous pipeline for processing a Document instance:
    1. Mark as processing
    2. Extract & clean text
    3. Chunk text
    4. Generate local embeddings
    5. Persist embeddings in user's FAISS index
    6. Store DocumentChunk records in DB
    7. Update Document status
    """
    from django.db import transaction

    from analyzer.models import Document, DocumentChunk
    from analyzer.services.embedding_service import get_embedding_service
    from analyzer.services.vector_store import UserVectorStore

    document.processing_status = Document.STATUS_PROCESSING
    document.error_message = ""
    document.save(update_fields=["processing_status", "error_message"])

    try:
        processor = DocumentProcessor()
        file_path = Path(document.file.path)
        sections = processor.extract_sections(file_path, document.file_type)
        chunks = processor.chunk_sections(sections)

        if not chunks:
            raise DocumentProcessingError("Document produced zero indexable chunks.")

        texts = [c.content for c in chunks]
        embedding_service = get_embedding_service()
        embeddings = embedding_service.embed_texts(texts)

        vector_store = UserVectorStore(user_id=document.user_id)
        chunk_metadata = [
            {
                "document_id": document.id,
                "document_name": document.original_name,
                "chunk_index": c.chunk_index,
                "page_number": c.page_number,
                "section_title": c.section_title,
            }
            for c in chunks
        ]
        vector_ids = vector_store.update_document_vectors(
            document_id=document.id,
            embeddings=embeddings,
            chunk_metadata=chunk_metadata,
        )

        with transaction.atomic():
            DocumentChunk.objects.filter(document=document).delete()
            chunk_objects = [
                DocumentChunk(
                    document=document,
                    user=document.user,
                    vector_id=vid,
                    chunk_index=c.chunk_index,
                    page_number=c.page_number,
                    section_title=c.section_title,
                    content=c.content,
                    token_count=c.token_count,
                )
                for c, vid in zip(chunks, vector_ids)
            ]
            DocumentChunk.objects.bulk_create(chunk_objects, batch_size=200)

            document.processing_status = Document.STATUS_INDEXED
            document.total_chunks = len(chunk_objects)
            document.indexed_at = timezone.now()
            document.error_message = ""
            document.save(
                update_fields=[
                    "processing_status",
                    "total_chunks",
                    "indexed_at",
                    "error_message",
                ]
            )

        logger.info(
            "Indexed document id=%s ('%s') for user_id=%s with %s chunks.",
            document.id,
            document.original_name,
            document.user_id,
            len(chunks),
        )
    except Exception as exc:
        logger.exception(
            "Failed to process document id=%s ('%s'): %s",
            document.id,
            document.original_name,
            exc,
        )
        document.processing_status = Document.STATUS_FAILED
        document.error_message = str(exc)[:1000]
        document.save(update_fields=["processing_status", "error_message"])
        raise
