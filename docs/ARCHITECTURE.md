# Architecture — TutorGPT (`tutor-gpt-rag`)

## 1. Architectural Style & Module Boundaries

TutorGPT is a **modular monolith Python 3.12 + FastAPI backend** designed to pair with a **Next.js TypeScript frontend** (planned P2), avoiding Celery, Redis, Kubernetes, LangChain, LlamaIndex, or LangGraph.

| Package | Responsibility | Current State |
| :--- | :--- | :--- |
| `core/` | Settings validation & PostgreSQL URL normalization (`config.py`), defense-in-depth redacting JSON logging (`logging.py`), sanitized error envelopes (`errors.py`), bounded sliding-window rate limiter (`rate_limit.py`), session/CSRF/recovery auth (`security.py`) | Implemented (P0–P1B) |
| `api/routes/` | `health.py` (`/health`, `/ready`), `sessions.py` (`/api/v1/sessions*`), `documents.py` (`/api/v1/documents*`, `/index`), `retrieval.py` (`/api/v1/retrieval/search`) | Implemented (P0–P1B) |
| `schemas/` | Pydantic v2 contracts (`health.py`, `errors.py`, `sessions.py`, `documents.py`, `retrieval.py`) | Implemented (P0–P1B) |
| `storage/` | SQLAlchemy 2.x ORM (`models.py`, `database.py`), Alembic migrations (`0001`, `0002`), `QdrantVectorStore` (`vector_store.py`), and `vector_cleanup_outbox` (`outbox.py`) | Implemented (P1A–P1B) |
| `ingestion/` | Streaming upload validation (`validation.py`), isolated `pypdf` subprocess parser (`pdf_parser.py`, `pdf_worker.py`), offline `BAAI/bge-small-en-v1.5` WordPiece chunker (`chunker.py`) | Implemented (P1A) |
| `providers/` | Modular `EmbeddingProvider`, lazy CPU ONNX `FastEmbedEmbeddingProvider`, `FakeEmbeddingProvider` (`embeddings.py`); Groq LLM provider planned P1C | Embeddings Implemented (P1B) |
| `rag/` | Code-preserving Okapi `BM25Index` + bounded `SessionBM25Cache` (`bm25.py`), `fuse_rrf` (`rrf.py`), scoped `execute_retrieval_search` (`retrieval_service.py`); context budgeter & citation verifier planned P1C | Retrieval Implemented (P1B) |

---

## 2. Database Design (`sessions`, `documents`, `document_chunks`, `vector_cleanup_outbox`)

- **Primary Engine:** PostgreSQL 16 (`psycopg[binary]`, with SQLite + `PRAGMA foreign_keys=ON` for lightweight unit tests).
- **Schema Decisions:**
  - `sessions`: UUID PK, HMAC-SHA256 `token_hash`, `csrf_token`, `expires_at` index, UTC timestamps.
  - `documents`: UUID PK, `session_id` FK (`ON DELETE CASCADE`), `content_sha256` unique per session (`uq_documents_session_content_sha256`), active lifecycle states (`uploaded | parsing | parsed | indexing | ready | failed`), `failure_stage` (`parsing | indexing | NULL`), `indexed_chunk_count`, `embedding_model`, `embedding_version`, `indexed_at` (added in Alembic `0002_p1b_indexing_and_cleanup_outbox`).
  - `document_chunks`: UUID PK, `document_id` FK (`ON DELETE CASCADE`), 1-based `page_number`, `chunk_index`, deterministic `chunk_uid`, canonical `text`, `token_count`, `(char_start, char_end)`. Ownership is not duplicated onto `document_chunks`.
  - `vector_cleanup_outbox`: Durable PostgreSQL table recording `(session_id, document_id, collection_name, reason, attempts, next_retry_at, last_error)` in the same transaction as document deletions, session deletions/expiries, and failed/interrupted indexing transitions.

---

## 3. Embedding Model & Qdrant Vector Store Architecture

- **Embedding Model:** `BAAI/bge-small-en-v1.5` (`MIT`, HF revision `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`), executed via `fastembed==0.10.0` (`Apache-2.0`) + `onnxruntime==1.32.0` (`MIT`) mapping to `Qdrant/bge-small-en-v1.5-onnx-Q` (`aa8f8b060edb00e03bfdd08813a2949946c8ba55`). Because `fastembed.TextEmbedding` has no `revision` keyword argument, `FastEmbedEmbeddingProvider` explicitly resolves `huggingface_hub.snapshot_download(repo_id=..., revision=...)` first and passes `specific_model_path=...` + `local_files_only=True` into `TextEmbedding`, ensuring pinned ONNX artifact loading.
- **Why FastEmbed ONNX:** Eliminates PyTorch (~1.5+ GB CUDA/CPU wheel footprint) and downloads only `~67 MB` quantized ONNX weights (`191.52 MB` total HuggingFace cache footprint on disk; `313.0 MB` peak container RSS measured in Linux `python:3.12-slim`).
- **Query vs. Passage Convention:** `fastembed`'s `OnnxTextEmbedding.query_embed` and `passage_embed` were verified to share identical `self.embed(...)` paths without internal instruction prefixing, so `FastEmbedEmbeddingProvider.embed_query` prepends `"Represent this sentence for searching relevant passages: "` at most once (`apply_query_prefix`), while `embed_passages` embeds raw passage text. Both validate token counts (`<= 512`), finite floats, `dim == 384`, and unit L2 normalization.
- **Zero Import-Time Side Effects:** Model initialization and Qdrant sockets are strictly lazy until first inference/indexing/search request.
- **Qdrant Schema (`tutorgpt_chunks`):**
  - Distance: `COSINE`, vector size: `384`.
  - Point IDs: Generation-scoped deterministic `uuid5(NAMESPACE_URL, f"tutorgpt:chunk:{chunk_id}:gen:{indexing_generation}")` making retries idempotent while preventing failed cleanup from touching newer generations.
  - Minimal Payload: `{session_id, document_id, chunk_id, indexing_generation, page_number, chunk_index, embedding_model, embedding_version}` — **raw document text is NOT duplicated in Qdrant**. PostgreSQL remains the authoritative source of ownership, document `ready` status, generation, and evidence text.
  - Collection Compatibility & Isolation: `ensure_collection_ready()` verifies existing size `== 384` and `COSINE` distance without deleting incompatible indexes. Remote Qdrant creates payload indexes on `session_id`, `document_id`, `indexing_generation`, `embedding_model`, and `embedding_version`, and searches strictly filter by `(session_id, allowed_document_ids, embedding_model, embedding_version)` so different models/revisions with identical dimensions cannot share search results.

---

## 4. Document Indexing & Cross-Store Consistency

1. **`POST /api/v1/documents/{document_id}/index`:** Acquires `indexing_semaphore` (`max_concurrent_indexing=2`), locks session & document rows (`FOR UPDATE`), returns immediately if `ready` with matching `(embedding_model, embedding_version, indexed_chunk_count == chunk_count)`, or rejects concurrent `indexing` (`409 INDEXING_IN_PROGRESS`). Otherwise increments `doc.indexing_generation` monotonically and marks `status="indexing"`.
2. **Threadpool Execution, Cancellation Honesty & Generation Fencing:** Embeds chunks and upserts batches of `16` to Qdrant inside `anyio.to_thread.run_sync` bounded by `INDEXING_TIMEOUT_SECONDS=60`. `asyncio.wait_for` cannot hard-kill an in-flight synchronous C++/ONNX `embed_passages` call mid-execution, so cooperative cancellation (`cancel_event`) and PostgreSQL generation checks run before and between Qdrant batch upserts, while `_finalize_document_ready` and `_mark_document_failed` strictly fence state transitions against `(status == "indexing" AND indexing_generation == expected_generation)` under `FOR UPDATE`.
3. **PostgreSQL + Qdrant Generation-Safe Outbox & Revalidation:** Failed indexing, timeouts, cancellations, stale recovery, and superseded generations enqueue `vector_cleanup_outbox` tagged with `indexing_generation` and `collection_name` so delayed cleanup from Attempt 1 can never delete Attempt 2's vectors. Document/session deletion enqueues `indexing_generation=None` to remove all generations. Every retrieval request finishes by revalidating `SessionRecord.expires_at > now`, `DocumentRecord.session_id == session`, `status == "ready"`, matching `(embedding_model, embedding_version)`, and `hit.indexing_generation == doc.indexing_generation` against PostgreSQL.

---

## 5. Retrieval Pipeline (`dense`, `bm25`, `hybrid`)

- **Dense Retrieval:** `FastEmbed.embed_query` -> Qdrant cosine similarity top-`20` filtered strictly by `(session_id, allowed_document_ids)`. Raw cosine scores are never treated as calibrated probabilities.
- **BM25 Lexical Retrieval:** Pure-Python Okapi BM25 (`k1=1.5, b=0.75`) using regex tokenization `[a-z0-9]+(?:[-_.][a-z0-9]+)*` plus delimiter sub-part emission so identifiers like `CS204-FICT`, `ERR_TOKEN_BUDGET`, and `v1.5` match both exact tokens and sub-terms. Indexed chunks per active session are cached in `SessionBM25Cache` (bounded `100` sessions LRU, `3,000` chunks/session) keyed by sorted `(doc_id, updated_at, indexed_chunk_count)` and explicitly invalidated on index, delete, or session expiry.
- **Hybrid RRF Fusion:** Combines deduplicated 1-based dense & BM25 candidate ranks (up to `20` each) using `score = sum(1 / (60 + rank))` (`rrf_k=60`), returning top-`5` (configurable up to `20`) with deterministic tie-breaking `(-rrf_score, min_rank, page_number, chunk_index, str(chunk_id))` rather than summing unnormalized cosine + BM25 scores.

---

## 6. Verified Dependency Licenses (PyPI Metadata)

| Package | Verified License | Scope | Notes |
| :--- | :--- | :--- | :--- |
| **`PyMuPDF` (`fitz`)** | Dual (`AGPL-3.0` / Commercial) | **Rejected** | Network-API copyleft trigger |
| **`pypdf`** | `BSD-3-Clause` | Runtime (P1A) | Digital PDF parser |
| **`fastembed`** / **`qdrant-client`** / **`tokenizers`** / **`python-multipart`** | `Apache-2.0` | Runtime (P1A–P1B) | ONNX embeddings, vector DB client, WordPiece tokenizer, upload |
| **`onnxruntime`** | `MIT` | Runtime (P1B) | CPU ONNX inference backend |
| **`fastapi` / `pydantic` / `SQLAlchemy` / `alembic` / `pytest` / `ruff`** | `MIT` | Runtime/Dev | API framework, ORM, migrations, QA |
| **`uvicorn` / `httpx` / `reportlab`** | `BSD-3-Clause` | Runtime/Dev (`reportlab`: dev-only) | ASGI server & synthetic PDF generation |
| **`pip-audit`** | `Apache-2.0` | Dev/CI | Vulnerability scanning |
| **`psycopg` / `psycopg-binary`** | `LGPL-3.0-only` | Runtime (P0) | PostgreSQL v3 driver |
