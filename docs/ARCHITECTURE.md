# Architecture — TutorGPT (`tutor-gpt-rag`)

## 1. Architectural Style & Module Boundaries

TutorGPT is a **modular monolith Python 3.12 + FastAPI backend** designed to pair with a **Next.js TypeScript frontend** (planned P2), avoiding Celery, Redis, Kubernetes, LangChain, LlamaIndex, or LangGraph.

| Package | Responsibility | Current State |
| :--- | :--- | :--- |
| `core/` | Settings & mode limit resolution (`config.py`), logging (`logging.py`), error envelopes (`errors.py`), rate limiter (`rate_limit.py`), session/mode/CSRF/recovery auth (`security.py`) | Implemented (P0–P4) |
| `api/routes/` | `health.py`, `sessions.py` (incl. `/capabilities`), `documents.py`, `retrieval.py`, `conversations.py` | Implemented (P0–P4) |
| `schemas/` | Pydantic v2 contracts (`health.py`, `errors.py`, `sessions.py`, `documents.py`, `retrieval.py`, `conversations.py`) | Implemented (P0–P4) |
| `storage/` | SQLAlchemy 2.x ORM (`models.py`, `database.py`), Alembic (`0001`–`0005`), `VectorStore` + `QdrantVectorStore` (`vector_store.py`), `PgVectorStore` (`pgvector_store.py`), `vector_cleanup_outbox` (`outbox.py`), `budgets.py` | Implemented (P1A–P4) |
| `ingestion/` | Streaming upload validation (`validation.py`), isolated `pypdf` subprocess parser (`pdf_parser.py`, `pdf_worker.py`), offline `BAAI/bge-small-en-v1.5` WordPiece chunker (`chunker.py`) | Implemented (P1A) |
| `providers/` | `EmbeddingProvider` (FastEmbed ONNX + Fake) (`embeddings.py`) and `LLMProvider` (`GroqLLMProvider` + `FakeLLMProvider`) (`llm.py`) | Implemented (P1B–P1C) |
| `rag/` | `BM25Index` + LRU cache (`bm25.py`), `fuse_rrf` (`rrf.py`), `retrieval_service.py`, `context_budget.py`, `prompting.py`, `citation_verifier.py`, `chat_service.py` | Implemented (P1B–P1C) |

---

## 2. Database Design (`sessions`, `documents`, `document_chunks`, `vector_cleanup_outbox`)

- **Primary Engine:** PostgreSQL 16 (`psycopg[binary]`, with SQLite + `PRAGMA foreign_keys=ON` for lightweight unit tests).
- **Schema Decisions:**
  - `sessions`: UUID PK, HMAC-SHA256 `token_hash`, `csrf_token`, `mode` (`'demo' | 'personal'`, added in `0005_p4_workspace_modes`), `ai_questions_used` (`>= 0`, added in `0005`), `expires_at` index, UTC timestamps.
  - `global_budget_windows` (Alembic `0005_p4_workspace_modes`): Keyed PostgreSQL counter rows (`global:personal_sessions`, `global:ingestions`, `global:outbound_llm`) updated under `SELECT ... FOR UPDATE` inside `budgets.py` so global ceilings survive restarts and session rotation.
  - `documents`: UUID PK, `session_id` FK (`ON DELETE CASCADE`), `content_sha256` unique per session (`uq_documents_session_content_sha256`), active lifecycle states (`uploaded | parsing | parsed | indexing | ready | failed`), `failure_stage` (`parsing | indexing | NULL`), `indexed_chunk_count`, `embedding_model`, `embedding_version`, `indexed_at` (added in Alembic `0002_p1b_indexing_and_cleanup_outbox`).
  - `document_chunks`: UUID PK, `document_id` FK (`ON DELETE CASCADE`), 1-based `page_number`, `chunk_index`, deterministic `chunk_uid`, canonical `text`, `token_count`, `(char_start, char_end)`. Ownership is not duplicated onto `document_chunks`.
  - `vector_cleanup_outbox`: Durable PostgreSQL table recording `(session_id, document_id, indexing_generation, collection_name, reason, attempts, next_retry_at, last_error)` in the same transaction as document deletions, session deletions/expiries, and failed/interrupted indexing transitions.
  - `chunk_embeddings` (Alembic `0004_p3_pgvector_embeddings`): PostgreSQL `pgvector` `VECTOR(384)` store with composite PK `(chunk_id, indexing_generation)`, cascade FKs (`chunk_id`, `document_id`, `session_id`), model/version columns, exact cosine search (`<=>`), and **zero raw document text duplication**.
  - `conversations` & `conversation_messages` (Alembic `0003_p1c_conversations`): Session-owned multi-turn Q&A records storing sequence numbers (`1..N`, unique per conversation), role, sanitized content, scoped document UUIDs, `answer_status`, verified `citations_json`, provider telemetry (`outbound_attempts`, tokens, latencies), and consent flag. Cascade deletion removes all conversations/messages when a session is deleted or expires; **deleting any cited document conservatively redacts the entire affected assistant response (`content` -> redacted tombstone, `error_code = SOURCE_DELETED_REDACTED`, all excerpts scrubbed) and excludes that redacted assistant message from future LLM history context.** Consistent `SessionRecord FOR UPDATE -> ConversationRecord FOR UPDATE` row lock ordering plus an in-process `ConversationTurnGuard` prevent concurrent turn corruption and enforce atomic conversation/message quotas across workers.

---

## 3. Embedding Model & Dual Vector Store Architecture (`PgVectorStore` & `QdrantVectorStore`)

- **Production vs. Local Selection (`VECTOR_STORE_PROVIDER`):** Both `PgVectorStore` (`pgvector_store.py`) and `QdrantVectorStore` (`vector_store.py`) implement the shared `VectorStore` protocol (`ensure_collection_ready`, `upsert_document_chunks`, `search`, `delete_document_vectors`, `delete_session_vectors`, `close`). Cloud production targets **`pgvector`** on Neon Free (`Vercel -> Private HF Docker Space -> Neon PostgreSQL + pgvector -> Groq`) while local Docker Compose & CI retain **`qdrant`** (`v1.13.4`) alongside real `pgvector` CI tests.
- **Embedding Model:** `BAAI/bge-small-en-v1.5` (`MIT`, HF revision `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`), executed via `fastembed==0.10.0` (`Apache-2.0`) + `onnxruntime==1.32.0` (`MIT`) mapping to `Qdrant/bge-small-en-v1.5-onnx-Q` (`aa8f8b060edb00e03bfdd08813a2949946c8ba55`). Because `fastembed.TextEmbedding` has no `revision` keyword argument, `FastEmbedEmbeddingProvider` explicitly resolves `huggingface_hub.snapshot_download(repo_id=..., revision=...)` first and passes `specific_model_path=...` + `local_files_only=True` into `TextEmbedding`, ensuring pinned ONNX artifact loading.
- **Why FastEmbed ONNX:** Eliminates PyTorch (~1.5+ GB CUDA/CPU wheel footprint) and downloads only `~67 MB` quantized ONNX weights (`191.52 MB` total HuggingFace cache footprint on disk; `313.0 MB` peak container RSS measured in Linux `python:3.12-slim`).
- **Query vs. Passage Convention:** `fastembed`'s `OnnxTextEmbedding.query_embed` and `passage_embed` were verified to share identical `self.embed(...)` paths without internal instruction prefixing, so `FastEmbedEmbeddingProvider.embed_query` prepends `"Represent this sentence for searching relevant passages: "` at most once (`apply_query_prefix`), while `embed_passages` embeds raw passage text. Both validate token counts (`<= 512`), finite floats, `dim == 384`, and unit L2 normalization.
- **Zero Import-Time Side Effects:** Model initialization and Qdrant/PG vector sockets are strictly lazy until first inference/indexing/search request.
- **PgVector & Qdrant Contracts (`384d`, Cosine, Generation Fencing):**
  - `PgVectorStore`: Validates PostgreSQL dialect, installed `vector` extension, and `vector(384)` column type before search/upsert; executes exact cosine nearest-neighbor search (`1 - cosine_distance`) joined directly against `documents.status == 'ready'` and matching `documents.indexing_generation`, bounded by transaction-local `statement_timeout`. Exact search is used initially without HNSW/IVFFlat until scale warrants approximate indexing.
  - `QdrantVectorStore` (`tutorgpt_chunks`): `COSINE`, `384d`, generation-scoped `uuid5` point IDs, minimal metadata payload, no raw text stored.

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

## 6. Grounded LLM Generation, Context Budgeting & Citation Verification (P1C)

1. **LLM Provider Abstraction (`backend/app/providers/llm.py`):**
   - `GroqLLMProvider` uses `httpx.Client(transport=HTTPTransport(retries=0), follow_redirects=False)` with lazy initialization and explicit timeouts (`GROQ_TIMEOUT_SECONDS=15.0`).
   - Verified production Groq model default: **`openai/gpt-oss-20b`** (`131,072` context window, native `json_schema` `strict: true` constrained decoding). Capability map also supports `openai/gpt-oss-120b` (`json_schema` strict) and `llama-3.3-70b-versatile` / `llama-3.1-8b-instant` (`json_object` mode with bounded repair retry).
   - Every actual external HTTP call (`GroqLLMProvider` initial attempt, transient retry, or JSON repair retry) reserves quota immediately before transmission (`outbound_llm:global`) **with zero refunds**; `FakeLLMProvider` reports `external_http_attempts = 0` separately from `fake_invocations` and `provider_invocations`.
2. **Model-Aware Context Budgeting (`context_budget.py`):**
   - Uses a dedicated conservative estimator (`ceil(max(chars/3.2, units*1.35)) + 4` + message overhead) rather than the BGE WordPiece embedding tokenizer (approximate; not an exact Groq BPE tokenizer).
   - Deduplicates chunks, estimates post-escaped XML blocks (`escape_untrusted_text`), admits **whole chunks only** within `CHAT_EVIDENCE_MAX_TOKENS=3000`, accounts for `ANSWER_JSON_SCHEMA` + `GROQ_MAX_OUTPUT_TOKENS=700` + `512`-token safety margin, and re-validates complete serialized prompt messages (including JSON repair prompts) via `validate_serialized_prompt_budget` before every LLM invocation.
3. **Multi-Turn Follow-Up & Prompt Boundaries (`prompting.py`, `chat_service.py`):**
   - Short or anaphoric follow-ups deterministically combine the previous non-redacted user turn with the current query before running hybrid retrieval (zero extra LLM query-rewriting calls).
   - Untrusted evidence and prior conversation history are escaped (`&`, `<`, `>`, `"`) inside `<evidence id="E1" ...>` and `<conversation_history>` tags; the model has zero tools, file access, or secret access.
4. **Deterministic Citation Verification & Authorization Linearization (`citation_verifier.py`, `chat_service.py`):**
   - Validates JSON schema (`status`: `answered | insufficient_evidence`, `segments[]` with explicit 1-to-1 `citations: [{evidence_id, quote}]`).
   - Verifies each quote occurs inside **its own explicitly paired `evidence_id` chunk** (rejecting cross-chunk or mismatched quotes), plus PostgreSQL session expiry, document readiness, and `(embedding_model, embedding_version)`.
   - Revalidates authorization and chunk availability immediately before every external HTTP attempt, immediately before retrieval-only fallback, and transactionally at PostgreSQL commit (`SessionRecord FOR UPDATE -> ConversationRecord FOR UPDATE`). Once an external HTTP payload is sent to Groq, in-flight transmission cannot be recalled, but commit linearization ensures deleted/expired data is never persisted or returned.
   - **Important Honesty Note:** Deterministic verification guarantees per-citation ID validity, quote presence, and live PostgreSQL authorization—it **cannot prove semantic entailment** or make the system hallucination-free.

---

## 7. Verified Dependency Licenses (PyPI Metadata)

| Package | Verified License | Scope | Notes |
| :--- | :--- | :--- | :--- |
| **`PyMuPDF` (`fitz`)** | Dual (`AGPL-3.0` / Commercial) | **Rejected** | Network-API copyleft trigger |
| **`pypdf`** | `BSD-3-Clause` | Runtime (P1A) | Digital PDF parser |
| **`fastembed`** / **`qdrant-client`** / **`tokenizers`** / **`python-multipart`** | `Apache-2.0` | Runtime (P1A–P1B) | ONNX embeddings, vector DB client, WordPiece tokenizer, upload |
| **`onnxruntime`** | `MIT` | Runtime (P1B) | CPU ONNX inference backend |
| **`fastapi` / `pydantic` / `pgvector` / `SQLAlchemy` / `alembic` / `pytest` / `ruff`** | `MIT` | Runtime/Dev | API framework, ORM, pgvector adapter, migrations, QA |
| **`uvicorn` / `httpx` / `reportlab`** | `BSD-3-Clause` | Runtime/Dev (`reportlab`: dev-only) | ASGI server & synthetic PDF generation |
| **`pip-audit`** | `Apache-2.0` | Dev/CI | Vulnerability scanning |
| **`psycopg` / `psycopg-binary`** | `LGPL-3.0-only` | Runtime (P0) | PostgreSQL v3 driver |

---

## 8. Frontend Architecture & Same-Origin Integration (Implemented P2)

- **Framework & Stack (`frontend/`):** Next.js `16.5.1` App Router, TypeScript (`strict: true`), Tailwind CSS v4, Lucide icons, TanStack Query v5, `react-markdown` + `remark-gfm` (zero raw HTML plugins + external image suppression), and `openapi-typescript` types generated directly from `frontend/openapi.json` (`frontend/lib/api/schema.d.ts`).
- **Same-Origin BFF Proxy (`app/api/`):**
  - `app/api/v1/[...path]/route.ts` forwards only strictly allowlisted backend paths (`isAllowedApiPath`) to `BACKEND_INTERNAL_URL`, enforcing streaming request body size caps (`readBoundedRequestBody`), upstream timeouts, `Cache-Control: no-store`, and strict `Set-Cookie` `Secure` preservation (never stripping `Secure` on non-local HTTPS traffic or via `X-Forwarded-Proto`).
  - `app/api/demo/route.ts` enforces CSRF verification on cookie-bearing sessions, coalesces concurrent initializations per session (`inFlightDemoBySession`), identifies the `4` synthetic sample PDFs (`cs204_lecture_notes.pdf`, `cs204_syllabus.pdf`, `cs204_benchmark_guide.pdf`, `untrusted_injection_sample.pdf`) via SHA-256 content hashes, and bounds new session creation rate.
  - `app/api/health/route.ts` exposes backend `/ready` checks at `/api/health` with a `5s` timeout.
- **Workspace Modules (`frontend/components/`):**
  - `LandingOnboarding`: Capabilities-driven dual mode entry (`Explore Demo` vs. `Study My Documents`), temporary storage & free-host wake guidance, 4-step pipeline overview, and independent portfolio disclaimer.
  - `DocumentLibrary`: Drag-and-drop/file-picker upload with real `XMLHttpRequest` multipart transfer %, dynamic mode/global quotas (`2` docs / `2 MiB` / `20` pages / `40` chunks for personal mode, SHA-256 demo notice for demo mode), authoritative backend badges, `OCR_REQUIRED` clarity, failed-upload/indexing retry controls, and native `<dialog>` delete confirmation.
  - `ConversationSidebar` & `ChatWorkspace`: Scope filtering, `AI Questions: used/max` header badge, paginated multi-turn Q&A, empty-workspace personal PDF prompt, explicit opt-in `ConsentDialog` (`external_processing_consented=false` by default, offering local retrieval-only mode on decline), distinct `"Simulated Fake Provider"` vs. grounded/fallback/redacted badges, compact diagnostics, and clickable `[E#]` badges opening canonical PostgreSQL evidence in `EvidenceDrawer`.
