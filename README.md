# Financial Report Analyzer Chatbot

A lightweight, production-ready **Financial Report Analyzer Chatbot** built with **Django**, **Google AI Studio (Gemini API via `google-genai`)**, **FAISS** persistent per-user vector storage, and **Sentence Transformers** (`all-MiniLM-L6-v2`) local embeddings.

No OpenAI or Streamlit dependencies are used.

---

## Features

- **User Authentication & Isolation**: Registration, login, logout, password validation, and strict per-user isolation for documents, FAISS vector indexes, and chat history.
- **Document Management Dashboard**: Drag-and-drop upload, search, status filtering, chunk inspection, and safe deletion for **PDF, DOCX, XLSX, CSV, and TXT** files.
- **Persistent Per-User FAISS Vector Store**:
  - Uses `faiss.IndexIDMap2(faiss.IndexFlatIP)` with stable vector IDs stored in `vector_store/users/user_<id>/`.
  - Persists `index.faiss`, `metadata.json`, and `index_config.json` atomically on disk.
  - Restores automatically across server restarts and supports clean vector deletion when a document is deleted.
- **RAG Pipeline with Google Gemini**:
  - Local query embedding -> Top-K FAISS retrieval -> Grounded Gemini prompt with conversation history -> Source citations (document name, page number, section).
  - Never fabricates financial figures; responds with a clear fallback when context is insufficient.
- **Modern Two-Column SaaS Chat UI**:
  - Built with Django Templates, HTML5, CSS3, and vanilla JavaScript (`fetch` API), with safe DOM rendering, multiline input (`Enter` to send, `Shift+Enter` for newline), document scoping, and session management (create, rename, delete).

---

## Project Structure

```text
financial_analyzer/
├── manage.py
├── config/
│   ├── settings.py
│   ├── urls.py
│   └── wsgi.py
├── analyzer/
│   ├── models.py
│   ├── views.py
│   ├── urls.py
│   ├── forms.py
│   ├── admin.py
│   ├── tests.py
│   ├── services/
│   │   ├── document_processor.py
│   │   ├── embedding_service.py
│   │   ├── vector_store.py
│   │   ├── rag_service.py
│   │   └── gemini_service.py
│   ├── templates/
│   │   └── analyzer/
│   │       ├── base.html
│   │       ├── login.html
│   │       ├── register.html
│   │       ├── dashboard.html
│   │       ├── documents.html
│   │       ├── document_detail.html
│   │       └── chat.html
│   └── static/
│       └── analyzer/
│           ├── css/style.css
│           └── js/chat.js
├── media/documents/
├── vector_store/users/
├── .env
├── .env.example
├── requirements.txt
└── README.md
```

---

## Setup & Installation

### 1. Create and Activate a Virtual Environment

```bash
cd financial_analyzer
python -m venv .venv
```

**Windows (PowerShell):**
```powershell
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux:**
```bash
source .venv/bin/activate
```

### 2. Install Dependencies

```bash
pip install -r requirements.txt
```

### 3. Configure Environment Variables

Copy `.env.example` to `.env` (already created for local dev) and set your Google AI Studio API key:

```env
DJANGO_SECRET_KEY=your-secret-key
DEBUG=True
ALLOWED_HOSTS=localhost,127.0.0.1

GEMINI_API_KEY=your-google-ai-studio-api-key
GEMINI_MODEL=gemini-2.5-flash

DATABASE_URL=
EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
FAISS_INDEX_PATH=vector_store/users
CHUNK_SIZE=800
CHUNK_OVERLAP=150
MAX_UPLOAD_SIZE_MB=25
RAG_TOP_K=5
CHAT_HISTORY_LIMIT=10
CHAT_RATE_LIMIT_PER_MINUTE=20
```

#### Changing the Gemini Model
Update `GEMINI_MODEL` in `.env` to any supported Google AI Studio model (for example `gemini-2.5-flash` or `gemini-2.5-pro`). No code changes are required.

### 4. Run Database Migrations

```bash
python manage.py makemigrations analyzer
python manage.py migrate
```

*(Optional)* Create an admin superuser:

```bash
python manage.py createsuperuser
```

### 5. Run the Development Server

```bash
python manage.py runserver
```

Open `http://127.0.0.1:8000/` in your browser, register an account, upload a financial report, and start chatting.

---

## Production Deployment Notes

1. Set `DEBUG=False` and generate a strong `DJANGO_SECRET_KEY`.
2. Set `ALLOWED_HOSTS` to your domain(s).
3. Configure `DATABASE_URL` with your PostgreSQL connection string (e.g., `postgres://user:pass@host:5432/dbname`).
4. Run `python manage.py collectstatic --noinput` (served via WhiteNoise).
5. Run with Gunicorn:
   ```bash
   gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 3
   ```
