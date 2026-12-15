# Architecture — TutorGPT (`tutor-gpt-rag`)

## 1. Architectural Style & Module Boundaries

TutorGPT is a **modular monolith Python 3.12 + FastAPI backend** designed to pair with a **Next.js TypeScript frontend** (planned P2), avoiding unnecessary microservices, Celery, Redis, LangChain, LlamaIndex, or LangGraph.

| Package | Responsibility | Current State |
| :--- | :--- | :--- |
| `core/` | Settings validation & PostgreSQL URL normalization (`config.py`), defense-in-depth redacting JSON logging (`logging.py`), sanitized error envelopes (`errors.py`), bounded sliding-window rate limiter (`rate_limit.py`), session/CSRF auth (`security.py`) | Implemented (P0 + P1A) |
| `api/routes/` | `health.py` (`/health`, `/ready`), `sessions.py` (`/api/v1/sessions*`), `documents.py` (`/api/v1/documents*`) | Implemented (P0 + P1A) |
| `schemas/` | Pydantic v2 contracts (`health.py`, `errors.py`, `sessions.py`, `documents.py`) | Implemented (P0 + P1A) |
| `storage/` | SQLAlchemy 2.x ORM (`models.py`, `database.py`) and Alembic migrations (`migrations/`) | Implemented (P1A) |
| `ingestion/` | Streaming upload validation (`validation.py`), isolated `pypdf` subprocess parser (`pdf_parser.py`, `pdf_worker.py`), offline `BAAI/bge-small-en-v1.5` WordPiece chunker (`chunker.py`) | Implemented (P1A) |
| `rag/` | Dense + BM25 + RRF retrieval, context token budgeting, citation checks, refusal | Package stub (Planned P1B) |
| `providers/` | FastEmbed (`BAAI/bge-small-en-v1.5`) and Groq LLM client abstraction | Package stub (Planned P1B) |

---

## 2. Database Design (`sessions`, `documents`, `document_chunks`)

- **Primary Engine:** PostgreSQL 16 (`psycopg[binary]`, with SQLite + `PRAGMA foreign_keys=ON` for lightweight unit tests).
- **Schema Decisions:**
  - `sessions`: UUID primary key, HMAC-SHA256 `token_hash` (never plaintext), `csrf_token`, `expires_at` index, UTC timestamps.
  - `documents`: UUID primary key, `session_id` FK (`ON DELETE CASCADE`), sanitized display `filename`, `content_sha256`, `file_size_bytes`, `page_count`, `extracted_char_count`, `chunk_count`, `status` (`uploaded | parsing | parsed | failed`), sanitized `error_code` / `error_message`, and `UniqueConstraint("session_id", "content_sha256")` for **session-scoped deduplication** without leaking cross-session document existence.
  - `document_chunks`: UUID primary key, `document_id` FK (`ON DELETE CASCADE`), 1-based `page_number`, `chunk_index`, deterministic `chunk_uid`, `text`, `token_count`, `char_start`, `char_end`, and `UniqueConstraint("document_id", "chunk_index")`. Ownership is **not** duplicated onto `document_chunks`; all chunk access joins through `documents.session_id`.
- **Reserved P1B States:** `indexing` and `ready` are intentionally disallowed by the P1A `ck_documents_valid_status` check constraint until Qdrant vector indexing is implemented in P1B.

---

## 3. Digital PDF Ingestion & Page-Aware Chunking Flow

1. **Early Multipart Guard (`UploadRequestSizeLimitMiddleware`):** Inspects `Content-Length` and streams `http.request` body chunks, returning `413 PAYLOAD_TOO_LARGE` before `python-multipart` buffers oversized bodies.
2. **Validation & Atomic Quota Reservation:** Sanitizes display filename, verifies `.pdf` extension + `%PDF-` signature, streams `64 KB` chunks into a server-generated UUID temp file while computing SHA-256, locks the parent `SessionRecord` (`SELECT ... FOR UPDATE` on PostgreSQL) inside a worker-thread transaction (`anyio.to_thread.run_sync`), prunes oldest `failed` records beyond `MAX_FAILED_DOCUMENTS_PER_SESSION=5` (excluding `failed` records from the `5`-doc / `25 MB` active quota), enforces deduplication (`uq_documents_session_content_sha256`), and guarantees temp-file and semaphore cleanup even on cancellation.
3. **Subprocess-Isolated Parsing (`pdf_worker.py`):** Runs `pypdf.PdfReader` inside a separate child process with best-effort POSIX `512 MB` `RLIMIT_AS` (not enforced on Windows), `100`-page cap, `500,000`-char extraction cap, encrypted/malformed rejection, scanned/image-only detection (`OCR_REQUIRED`), and `proc.kill()` + `wait()` on timeout (`30s`) or request cancellation. Startup and periodic lifespan tasks also recover stale `uploaded`/`parsing` records (`INTERRUPTED_PROCESSING`) and purge expired sessions.
4. **Parser Selection:** Measured `pypdf 7.4.0` extraction on the synthetic corpus (`data/samples/cs204_lecture_notes.pdf`, `cs204_syllabus.pdf`) cleanly preserved headings, identifiers (`CS204-FICT`), and table row text, so `pdfplumber` was **not** added in P1A.
5. **Deterministic Token Chunking (`chunker.py`):** Uses `tokenizers` (`Apache-2.0`) with the offline `BAAI/bge-small-en-v1.5` (`MIT`) `tokenizer.json` (`711 KB`, zero model weights downloaded), splitting within each page independently (`target=384`, `overlap=64`, `max_chunks=600`) and independently re-tokenizing each sliced chunk to verify `add_special_tokens=True <= 512` and exact `(char_start, char_end)` source offsets.

---

## 4. Dependency Licensing Review (PyPI Verified)

| Package | Verified PyPI License | Status | Notes |
| :--- | :--- | :--- | :--- |
| **`PyMuPDF` (`fitz`)** | Dual (`AGPL-3.0` / Commercial) | **Rejected** | Network-API copyleft trigger |
| **`pypdf`** | `BSD-3-Clause` | **Installed (P1A)** | Primary digital PDF parser |
| **`python-multipart`** | `Apache-2.0` | **Installed (P1A)** | Multipart upload parsing |
| **`tokenizers`** | `Apache-2.0` | **Installed (P1A)** | Offline BGE WordPiece tokenization |
| **`fastapi` / `pydantic` / `pydantic-settings` / `SQLAlchemy` / `alembic` / `pytest` / `ruff`** | `MIT` | **Installed (P0–P1A)** | Core backend, ORM & tooling |
| **`uvicorn` / `httpx` / `reportlab`** | `BSD-3-Clause` (`reportlab`: dev-only) | **Installed (P0–P1A)** | Server, HTTP client & synthetic PDF gen |
| **`pip-audit`** | `Apache-2.0` | **Installed (P0 dev)** | Supply-chain CVE auditing |
| **`psycopg` / `psycopg-binary`** | `LGPL-3.0-only` | **Installed (P0)** | PostgreSQL v3 driver |
| **`pdfplumber` / `python-docx`** | `MIT` | **Planned (if needed)** | Fallback table / DOCX support |
| **`fastembed` / `qdrant-client` / `rank-bm25` / `groq` / `pytesseract`** | `Apache-2.0` | **Planned (P1B+)** | Embeddings, vector DB, LLM & post-V1 OCR |

> **Repository License:** No final OSS `LICENSE` file is committed yet pending final ownership and dependency review.

---

## 5. Planned Evaluation Strategy (P2)

- Retain the 28-question synthetic golden corpus with held-out tuning separation.
- Separate deterministic unit tests, mocked integration tests, offline retrieval benchmarks (`Recall@k`, `Precision@k`, `MRR@k`, latency comparing dense-only, BM25-only, and hybrid RRF on identical evidence labels), and opt-in live LLM evaluation (`--mode live`).
- Never reuse historical academic evaluation metrics or fabricate scores.
