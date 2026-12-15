# Project Progress — TutorGPT (`tutor-gpt-rag`)

**Current Phase:** P1B Merged — Starting **P1C: Grounded LLM Generation & Citations**  
**Merged P0 PR #1 (`main`):** [`9f601d6`](https://github.com/Arulpathi/tutor-gpt-rag/commit/9f601d6f96b191edcdcc7dfc377ac76ee68973ec) ([CI Run `49356403916`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49356403916))  
**Merged P1A PR #2 (`main`):** [`3a12cda`](https://github.com/Arulpathi/tutor-gpt-rag/commit/3a12cdaf13bbaa698b9eba67097d07eb9eb56a9f) ([CI Run `49474497995`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49474497995))  
**Merged P1B PR #3 (`main`):** [`5825d16`](https://github.com/Arulpathi/tutor-gpt-rag/commit/5825d162c66de4238042cffc011dacf6bfeb0760) ([CI Run `49483991323`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49483991323))  
**Original Repo Status:** `Arulpathi/TutorGPT` verified `PRIVATE` (`forkCount: 0`, `stargazerCount: 0`)

---

## Completed Milestones

### P0 — Clean Foundation & Backend Skeleton (Merged)

- [x] `Arulpathi/TutorGPT` set to `PRIVATE`; clean private repository `Arulpathi/tutor-gpt-rag` initialized with GitHub noreply metadata.
- [x] Non-blocking `GET /health` & `GET /ready`, settings validation, PostgreSQL URL normalization, redacting JSON logging, server-side `request.state.request_id`, localhost-bound Compose ports (`5433`/`6333`), Docker & CI.

### P1A — Secure Session Management, PostgreSQL Schema & Digital PDF Ingestion (Merged)

- [x] **Anonymous Sessions & Auth:** `POST/GET/DELETE /api/v1/sessions*` using HMAC-SHA256 hashed server credentials, `HttpOnly` + `SameSite=Lax` cookies, `Origin`/`Sec-Fetch-Site`/`X-CSRF-Token` checks, session expiry/purge, and sliding-window rate limiting.
- [x] **PostgreSQL & Alembic (`0001`):** `sessions`, `documents`, `document_chunks` with UUID PKs, `ON DELETE CASCADE`, session-scoped `content_sha256` uniqueness, and atomic `FOR UPDATE` quota enforcement.
- [x] **Isolated PDF Parsing & Chunking:** Early `413` ASGI multipart guard, streaming temp writes with guaranteed cleanup, subprocess `pypdf` (`30s` kill timeout, scanned `OCR_REQUIRED` rejection), and deterministic `384`/`64`-token page-aware chunking.

### P1B — Embeddings, Qdrant Vector Indexing & Hybrid RRF Retrieval (Merged)

- [x] **Modular `EmbeddingProvider` (`backend/app/providers/embeddings.py`):** Lazy CPU ONNX `FastEmbedEmbeddingProvider` (`BAAI/bge-small-en-v1.5` @ `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`, `Qdrant/bge-small-en-v1.5-onnx-Q`, `dim=384`, batch `16`, non-double-prefixed query instruction, `<= 512` token check, L2 normalization) + deterministic `FakeEmbeddingProvider` for offline CI. Zero network/downloads on import.
- [x] **Qdrant Abstraction (`backend/app/storage/vector_store.py`):** Remote HTTP, Compose, and `:memory:` modes; `384d` cosine compatibility validation (never silently deletes mismatched collections); deterministic `uuid5` point IDs; minimal metadata payload with zero duplicated raw chunk text; remote `KEYWORD` payload indexes on `session_id` and `document_id`.
- [x] **Indexing Lifecycle & Outbox Consistency (`0002`, `outbox.py`, `documents.py`):** Extended lifecycle (`uploaded -> parsing -> parsed -> indexing -> ready | failed` with `failure_stage`), `POST /api/v1/documents/{document_id}/index` idempotency + partial-upsert recovery + stale `indexing` recovery, and transactional `vector_cleanup_outbox` with backoff + PostgreSQL ownership revalidation on reads.
- [x] **Dense, BM25 & Hybrid RRF Retrieval (`rag/`, `routes/retrieval.py`):** Code-preserving Okapi `BM25Index` + bounded `SessionBM25Cache` (LRU, explicit invalidation), 1-based `fuse_rrf` (`k=60`, candidate `20`, top `5`), and `POST /api/v1/retrieval/search` enforcing CSRF, ownership, and `ready` state.
- [x] **Extended Synthetic Corpus & Reproducible Benchmark (`eval/`):** Added `cs204_benchmark_guide.pdf` (`4` synthetic PDFs total), `28`-query `dev` (`14`) + `held_out` (`14`) benchmark (`eval/benchmark_dataset.json`), and CLI runner (`eval/run_retrieval_eval.py`).
- [x] **Verified Local Checks (Python 3.12 Container + Compose Stack):**
  - `ruff check .` & `ruff format --check .` passed (`70 files already formatted`).
  - Unit & in-memory `pytest -v` passed (`91 passed, 4 skipped` without `TEST_POSTGRES_URL`).
  - Real PostgreSQL 16 + Real Qdrant v1.13.4 integration `pytest -v backend/tests/test_postgres_integration.py` passed (`4 passed in 7.55s`).
  - `pip-audit -r requirements-dev.txt` passed (`No known vulnerabilities found`).
  - Full Docker Compose smoke test (`postgres:16-alpine` + `qdrant:v1.13.4` + `backend`) passed (`GET /health` `200`, `GET /ready` `200`).
  - Generation-safe outbox vector cleanup, cooperative indexing timeout/cancellation fencing, HF ONNX revision pinning (`snapshot_download` + `specific_model_path`), cross-model/version filtering, and mid-retrieval session expiration revalidation verified by regression tests.
  - Real FastEmbed `BAAI/bge-small-en-v1.5` benchmark (`all` `24` ans / `4` unans): `dense` MRR@5 `0.872`, `bm25` MRR@5 `0.979`, `hybrid` MRR@5 `0.958` (`held_out` `hybrid` MRR@5 `1.000`), `0` isolation violations (`docs/EVALUATION.md`, `docs/INTERVIEW_GUIDE.md`).

---

## Next Milestone: P1C — Groq LLM Synthesis, Context Budgeting & Citation Verification

- [ ] Groq LLM provider abstraction behind modular interface + bounded retries/timeouts.
- [ ] Context token budgeter, untrusted `<evidence>` framing, strict chunk citation verification, and grounded refusal on insufficient evidence.
- [ ] Conversational history persistence & `/api/v1/chat` endpoint + opt-in live LLM evaluation.
