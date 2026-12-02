from django.contrib import admin

from .models import ChatMessage, ChatSession, Document, DocumentChunk


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = (
        "original_name",
        "user",
        "file_type",
        "file_size_display",
        "processing_status",
        "total_chunks",
        "uploaded_at",
        "indexed_at",
    )
    list_filter = ("processing_status", "file_type", "uploaded_at")
    search_fields = ("original_name", "user__username", "user__email")
    readonly_fields = ("uploaded_at", "indexed_at", "total_chunks")


@admin.register(DocumentChunk)
class DocumentChunkAdmin(admin.ModelAdmin):
    list_display = (
        "document",
        "user",
        "vector_id",
        "chunk_index",
        "page_number",
        "token_count",
    )
    list_filter = ("user",)
    search_fields = ("document__original_name", "content")


class ChatMessageInline(admin.TabularInline):
    model = ChatMessage
    extra = 0
    readonly_fields = ("role", "content", "retrieved_sources", "created_at")


@admin.register(ChatSession)
class ChatSessionAdmin(admin.ModelAdmin):
    list_display = ("title", "user", "selected_document", "created_at", "updated_at")
    list_filter = ("user", "created_at")
    search_fields = ("title", "user__username")
    inlines = [ChatMessageInline]


@admin.register(ChatMessage)
class ChatMessageAdmin(admin.ModelAdmin):
    list_display = ("session", "role", "created_at")
    list_filter = ("role", "created_at")
    search_fields = ("content", "session__title")
