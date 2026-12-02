import json
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from analyzer.forms import DocumentUploadForm, LoginForm, RegisterForm
from analyzer.models import ChatMessage, ChatSession, Document
from analyzer.services.document_processor import (
    DocumentProcessingError,
    DocumentProcessor,
    process_and_index_document,
)
from analyzer.services.gemini_service import GeminiServiceError
from analyzer.services.rag_service import RAGService
from analyzer.services.vector_store import UserVectorStore

logger = logging.getLogger("analyzer")


def _is_rate_limited(user_id: int) -> bool:
    """Simple per-user fixed-window rate limiter for chat requests."""
    limit = getattr(settings, "CHAT_RATE_LIMIT_PER_MINUTE", 20)
    if limit <= 0:
        return False
    cache_key = f"chat_rate_limit_user_{user_id}"
    current = cache.get(cache_key)
    if current is None:
        cache.set(cache_key, 1, timeout=60)
        return False
    if int(current) >= limit:
        return True
    try:
        cache.incr(cache_key)
    except ValueError:
        cache.set(cache_key, 1, timeout=60)
    return False


# ==============================================================================
# Authentication Views
# ==============================================================================


def register_view(request):
    if request.user.is_authenticated:
        return redirect("analyzer:dashboard")

    if request.method == "POST":
        form = RegisterForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(request, "Account created successfully. Welcome!")
            return redirect("analyzer:dashboard")
    else:
        form = RegisterForm()

    return render(request, "analyzer/register.html", {"form": form})


def login_view(request):
    if request.user.is_authenticated:
        return redirect("analyzer:dashboard")

    if request.method == "POST":
        form = LoginForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            next_url = request.GET.get("next") or "analyzer:dashboard"
            return redirect(next_url)
    else:
        form = LoginForm(request)

    return render(request, "analyzer/login.html", {"form": form})


@require_POST
def logout_view(request):
    logout(request)
    messages.info(request, "You have been logged out.")
    return redirect("analyzer:login")


# ==============================================================================
# Dashboard & Document Management Views
# ==============================================================================


@login_required
@require_GET
def dashboard_view(request):
    user_docs = Document.objects.filter(user=request.user)
    query = request.GET.get("q", "").strip()
    if query:
        user_docs = user_docs.filter(
            Q(original_name__icontains=query) | Q(file_type__icontains=query)
        )

    all_user_docs = Document.objects.filter(user=request.user)
    total_documents = all_user_docs.count()
    total_indexed = all_user_docs.filter(
        processing_status=Document.STATUS_INDEXED
    ).count()
    total_failed = all_user_docs.filter(
        processing_status=Document.STATUS_FAILED
    ).count()
    total_chunks = (
        all_user_docs.aggregate(total=Sum("total_chunks")).get("total") or 0
    )
    recent_documents = user_docs[:8]

    context = {
        "total_documents": total_documents,
        "total_indexed": total_indexed,
        "total_failed": total_failed,
        "total_chunks": total_chunks,
        "recent_documents": recent_documents,
        "search_query": query,
        "max_upload_mb": settings.MAX_UPLOAD_SIZE_MB,
        "allowed_extensions": sorted(settings.ALLOWED_DOCUMENT_EXTENSIONS),
    }
    return render(request, "analyzer/dashboard.html", context)


@login_required
@require_GET
def documents_view(request):
    docs = Document.objects.filter(user=request.user)
    query = request.GET.get("q", "").strip()
    status_filter = request.GET.get("status", "").strip()

    if query:
        docs = docs.filter(
            Q(original_name__icontains=query) | Q(file_type__icontains=query)
        )
    if status_filter in {
        Document.STATUS_PENDING,
        Document.STATUS_PROCESSING,
        Document.STATUS_INDEXED,
        Document.STATUS_FAILED,
    }:
        docs = docs.filter(processing_status=status_filter)

    paginator = Paginator(docs, 15)
    page_obj = paginator.get_page(request.GET.get("page"))

    context = {
        "page_obj": page_obj,
        "documents": page_obj.object_list,
        "search_query": query,
        "status_filter": status_filter,
        "max_upload_mb": settings.MAX_UPLOAD_SIZE_MB,
        "allowed_extensions": sorted(settings.ALLOWED_DOCUMENT_EXTENSIONS),
    }
    return render(request, "analyzer/documents.html", context)


@login_required
@require_POST
def document_upload_view(request):
    is_ajax = (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in request.headers.get("Accept", "")
    )
    form = DocumentUploadForm(request.POST, request.FILES)
    if not form.is_valid():
        error_msg = "; ".join(
            err for errs in form.errors.values() for err in errs
        ) or "Invalid file upload."
        if is_ajax:
            return JsonResponse({"ok": False, "error": error_msg}, status=400)
        messages.error(request, error_msg)
        return redirect("analyzer:documents")

    uploaded_file = form.cleaned_data["file"]
    file_type, file_size = DocumentProcessor.validate_file(uploaded_file)

    doc = Document.objects.create(
        user=request.user,
        file=uploaded_file,
        original_name=uploaded_file.name[:255],
        file_type=file_type,
        file_size=file_size,
        processing_status=Document.STATUS_PENDING,
    )

    try:
        process_and_index_document(doc)
    except DocumentProcessingError as exc:
        if is_ajax:
            return JsonResponse(
                {
                    "ok": False,
                    "error": str(exc),
                    "document_id": doc.id,
                    "status": doc.processing_status,
                },
                status=422,
            )
        messages.error(request, f"Uploaded '{doc.original_name}', but indexing failed: {exc}")
        return redirect("analyzer:documents")
    except Exception as exc:
        if is_ajax:
            return JsonResponse(
                {
                    "ok": False,
                    "error": f"Indexing failed: {exc}",
                    "document_id": doc.id,
                    "status": doc.processing_status,
                },
                status=500,
            )
        messages.error(request, f"Indexing failed for '{doc.original_name}': {exc}")
        return redirect("analyzer:documents")

    if is_ajax:
        return JsonResponse(
            {
                "ok": True,
                "document": {
                    "id": doc.id,
                    "original_name": doc.original_name,
                    "file_type": doc.file_type.upper(),
                    "file_size": doc.file_size_display,
                    "status": doc.processing_status,
                    "total_chunks": doc.total_chunks,
                },
            }
        )

    messages.success(
        request,
        f"'{doc.original_name}' uploaded and indexed ({doc.total_chunks} chunks).",
    )
    return redirect("analyzer:documents")


@login_required
@require_GET
def document_detail_view(request, pk: int):
    doc = get_object_or_404(Document, pk=pk, user=request.user)
    chunks_qs = doc.chunks.all().order_by("chunk_index")
    paginator = Paginator(chunks_qs, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "analyzer/document_detail.html",
        {
            "document": doc,
            "page_obj": page_obj,
            "chunks": page_obj.object_list,
        },
    )


@login_required
@require_POST
def document_delete_view(request, pk: int):
    doc = get_object_or_404(Document, pk=pk, user=request.user)
    doc_name = doc.original_name
    doc_id = doc.id

    try:
        vector_store = UserVectorStore(user_id=request.user.id)
        vector_store.delete_document_vectors(doc_id)
    except Exception as exc:
        logger.exception("Error deleting vectors for doc_id=%s: %s", doc_id, exc)

    if doc.file:
        doc.file.delete(save=False)
    doc.delete()

    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    if is_ajax:
        return JsonResponse({"ok": True, "deleted_id": doc_id})

    messages.success(request, f"Deleted '{doc_name}' and removed its indexed vectors.")
    next_url = request.POST.get("next") or "analyzer:documents"
    return redirect(next_url)


# ==============================================================================
# Chatbot & Chat History Views
# ==============================================================================


@login_required
@require_GET
def chat_view(request, session_id: int = None):
    sessions = ChatSession.objects.filter(user=request.user).order_by("-updated_at")
    indexed_documents = Document.objects.filter(
        user=request.user,
        processing_status=Document.STATUS_INDEXED,
    ).order_by("-uploaded_at")

    active_session = None
    chat_messages = []
    if session_id is not None:
        active_session = get_object_or_404(ChatSession, pk=session_id, user=request.user)
        chat_messages = list(active_session.messages.order_by("created_at"))

    selected_doc_id = request.GET.get("doc")
    if not selected_doc_id and active_session and active_session.selected_document_id:
        selected_doc_id = str(active_session.selected_document_id)

    context = {
        "sessions": sessions,
        "active_session": active_session,
        "chat_messages": chat_messages,
        "indexed_documents": indexed_documents,
        "selected_doc_id": selected_doc_id or "",
        "example_prompts": [
            "Summarize my financial report.",
            "What is the total revenue?",
            "Compare revenue across financial years.",
            "Identify the major expenses.",
            "What are the key financial risks?",
        ],
        "max_upload_mb": settings.MAX_UPLOAD_SIZE_MB,
    }
    return render(request, "analyzer/chat.html", context)


@login_required
@require_POST
def chat_send_message_view(request):
    if _is_rate_limited(request.user.id):
        return JsonResponse(
            {
                "ok": False,
                "error": "Rate limit exceeded. Please wait a moment before sending more messages.",
            },
            status=429,
        )

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": "Invalid JSON request body."}, status=400)

    question = (payload.get("message") or "").strip()
    if not question:
        return JsonResponse({"ok": False, "error": "Message cannot be empty."}, status=400)

    session_id = payload.get("session_id")
    raw_doc_id = payload.get("document_id")
    document_id = None
    if raw_doc_id not in (None, "", "all"):
        try:
            document_id = int(raw_doc_id)
        except (TypeError, ValueError):
            return JsonResponse({"ok": False, "error": "Invalid document selection."}, status=400)

    if session_id:
        session = get_object_or_404(ChatSession, pk=session_id, user=request.user)
    else:
        selected_doc = None
        if document_id is not None:
            selected_doc = Document.objects.filter(
                pk=document_id,
                user=request.user,
                processing_status=Document.STATUS_INDEXED,
            ).first()
        session = ChatSession.objects.create(
            user=request.user,
            title="New Chat",
            selected_document=selected_doc,
        )

    try:
        rag = RAGService()
        result = rag.answer_question(
            user=request.user,
            session=session,
            question=question,
            document_id=document_id,
        )
    except ValueError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)
    except GeminiServiceError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=502)
    except Exception as exc:
        logger.exception("Unexpected RAG error for user_id=%s: %s", request.user.id, exc)
        return JsonResponse(
            {"ok": False, "error": "An unexpected error occurred while analyzing your documents."},
            status=500,
        )

    return JsonResponse(
        {
            "ok": True,
            "session_id": session.id,
            "session_title": result.session_title,
            "user_message": {
                "id": result.user_message.id,
                "role": result.user_message.role,
                "content": result.user_message.content,
                "created_at": result.user_message.created_at.isoformat(),
            },
            "assistant_message": {
                "id": result.assistant_message.id,
                "role": result.assistant_message.role,
                "content": result.assistant_message.content,
                "sources": result.sources,
                "created_at": result.assistant_message.created_at.isoformat(),
            },
        }
    )


@login_required
@require_POST
def chat_rename_session_view(request, session_id: int):
    session = get_object_or_404(ChatSession, pk=session_id, user=request.user)
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": "Invalid JSON."}, status=400)

    new_title = (payload.get("title") or "").strip()
    if not new_title:
        return JsonResponse({"ok": False, "error": "Title cannot be empty."}, status=400)

    session.title = new_title[:255]
    session.save(update_fields=["title", "updated_at"])
    return JsonResponse({"ok": True, "session_id": session.id, "title": session.title})


@login_required
@require_POST
def chat_delete_session_view(request, session_id: int):
    session = get_object_or_404(ChatSession, pk=session_id, user=request.user)
    session.delete()
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return JsonResponse({"ok": True, "deleted_id": session_id})
    return redirect("analyzer:chat")
