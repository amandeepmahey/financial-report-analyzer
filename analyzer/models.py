import os
import uuid
from django.conf import settings
from django.db import models


def user_document_upload_path(instance, filename: str) -> str:
    """Store uploaded files in user-isolated subdirectories with UUID filenames."""
    ext = os.path.splitext(filename)[1].lower()
    safe_name = f"{uuid.uuid4().hex}{ext}"
    return f"documents/user_{instance.user_id}/{safe_name}"


class Document(models.Model):
    """Represents an uploaded financial document owned by a specific user."""

    FILE_TYPE_PDF = "pdf"
    FILE_TYPE_DOCX = "docx"
    FILE_TYPE_XLSX = "xlsx"
    FILE_TYPE_CSV = "csv"
    FILE_TYPE_TXT = "txt"

    FILE_TYPE_CHOICES = [
        (FILE_TYPE_PDF, "PDF"),
        (FILE_TYPE_DOCX, "DOCX"),
        (FILE_TYPE_XLSX, "XLSX"),
        (FILE_TYPE_CSV, "CSV"),
        (FILE_TYPE_TXT, "TXT"),
    ]

    STATUS_PENDING = "pending"
    STATUS_PROCESSING = "processing"
    STATUS_INDEXED = "indexed"
    STATUS_FAILED = "failed"

    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_PROCESSING, "Processing"),
        (STATUS_INDEXED, "Indexed"),
        (STATUS_FAILED, "Failed"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="documents",
    )
    file = models.FileField(upload_to=user_document_upload_path)
    original_name = models.CharField(max_length=255)
    file_type = models.CharField(max_length=16, choices=FILE_TYPE_CHOICES)
    file_size = models.PositiveBigIntegerField(default=0)
    uploaded_at = models.DateTimeField(auto_now_add=True, db_index=True)
    processing_status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
        db_index=True,
    )
    error_message = models.TextField(blank=True, default="")
    total_chunks = models.PositiveIntegerField(default=0)
    indexed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-uploaded_at"]
        indexes = [
            models.Index(fields=["user", "processing_status"]),
            models.Index(fields=["user", "-uploaded_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.original_name} ({self.user.username})"

    @property
    def file_size_display(self) -> str:
        """Return human-readable file size."""
        size = float(self.file_size)
        for unit in ["B", "KB", "MB", "GB"]:
            if size < 1024.0:
                return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
            size /= 1024.0
        return f"{size:.1f} TB"


class DocumentChunk(models.Model):
    """Stores chunk metadata and maps each chunk to its persistent FAISS vector ID."""

    document = models.ForeignKey(
        Document,
        on_delete=models.CASCADE,
        related_name="chunks",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="document_chunks",
    )
    vector_id = models.BigIntegerField(db_index=True)
    chunk_index = models.PositiveIntegerField()
    page_number = models.PositiveIntegerField(null=True, blank=True)
    section_title = models.CharField(max_length=255, blank=True, default="")
    content = models.TextField()
    token_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["document", "chunk_index"]
        unique_together = [("user", "vector_id")]
        indexes = [
            models.Index(fields=["user", "vector_id"]),
            models.Index(fields=["document", "chunk_index"]),
        ]

    def __str__(self) -> str:
        return f"{self.document.original_name} [chunk {self.chunk_index}]"


class ChatSession(models.Model):
    """Represents a user's conversation thread."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="chat_sessions",
    )
    title = models.CharField(max_length=255, default="New Chat")
    selected_document = models.ForeignKey(
        Document,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="chat_sessions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True, db_index=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["user", "-updated_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.title} ({self.user.username})"


class ChatMessage(models.Model):
    """Stores individual user or assistant messages within a ChatSession."""

    ROLE_USER = "user"
    ROLE_ASSISTANT = "assistant"
    ROLE_SYSTEM = "system"

    ROLE_CHOICES = [
        (ROLE_USER, "User"),
        (ROLE_ASSISTANT, "Assistant"),
        (ROLE_SYSTEM, "System"),
    ]

    session = models.ForeignKey(
        ChatSession,
        on_delete=models.CASCADE,
        related_name="messages",
    )
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)
    content = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    retrieved_sources = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["session", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"[{self.role}] {self.content[:50]}"
