# Project Progress — TutorGPT (`tutor-gpt-rag`)

**Current Phase:** P1A Merged — Starting **P1B: Embeddings & Hybrid Retrieval**  
**Merged P0 PR #1 (`main`):** [`9f601d6`](https://github.com/Arulpathi/tutor-gpt-rag/commit/9f601d6f96b191edcdcc7dfc377ac76ee68973ec) ([CI Run `49356403916`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49356403916))  
**Merged P1A PR #2 (`main`):** [`3a12cda`](https://github.com/Arulpathi/tutor-gpt-rag/commit/3a12cdaf13bbaa698b9eba67097d07eb9eb56a9f) ([CI Run `49474497995`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49474497995))  
**Original Repo Status:** `Arulpathi/TutorGPT` verified `PRIVATE` (`forkCount: 0`, `stargazerCount: 0`)

---

## Completed Milestones

### P0 — Clean Foundation & Backend Skeleton (Merged)

- [x] `Arulpathi/TutorGPT` set to `PRIVATE`; clean private repository `Arulpathi/tutor-gpt-rag` initialized with GitHub noreply metadata.
- [x] Non-blocking `GET /health` & `GET /ready`, settings validation, PostgreSQL URL normalization, redacting JSON logging, server-side `request.state.request_id`, localhost-bound Compose ports (`5433`/`6333`), Docker & CI.

### P1A — Secure Session Management, PostgreSQL Schema & Digital PDF Ingestion (Merged)

- [x] **Anonymous Sessions & Auth:** `POST /api/v1/sessions`, `GET /api/v1/sessions/current`, `DELETE /api/v1/sessions/current` using server-issued `secrets.token_urlsafe` credentials stored as HMAC-SHA256 hashes, `HttpOnly` + `SameSite=Lax` cookies, `Origin`/`Sec-Fetch-Site`/`X-CSRF-Token` checks, session expiry/purge, and sliding-window rate limiting.
- [x] **PostgreSQL & Alembic Persistence:** `sessions`, `documents`, `document_chunks` ORM models and initial Alembic migration (`0001_p1a_initial_schema`) with UUID PKs, `ON DELETE CASCADE`, session-scoped `content_sha256` uniqueness, explicit P1A status constraints (`uploaded -> parsing -> parsed | failed`), and zero duplicated `session_id` on `document_chunks`.
- [x] **Secure PDF Upload & Isolated Parsing:** `POST/GET/DELETE /api/v1/documents`, `GET /api/v1/documents/{document_id}/chunks`, early ASGI `UploadRequestSizeLimitMiddleware` (`413` before multipart buffering), streaming temp writes with guaranteed cleanup, `pypdf` inside a killable child subprocess (`pdf_worker.py`, `30s` timeout, `100`-page cap, `500,000`-char cap, POSIX `512 MB` `RLIMIT_AS`), encrypted/malformed/empty rejection, and scanned/image-only detection (`OCR_REQUIRED`).
- [x] **Page-Aware Token Chunking:** Deterministic chunking (`384` tokens target, `64` overlap, no cross-page splitting, `600`-chunk cap, exact source offsets) using offline `BAAI/bge-small-en-v1.5` WordPiece `tokenizer.json` (`711 KB`, zero embedding model weights downloaded).
- [x] **Synthetic Corpus & Documentation:** Reproducible corpus generator (`scripts/generate_synthetic_corpus.py`), synthetic PDFs in `data/samples/`, `docs/API.md`, updated `README.md`, `docs/ARCHITECTURE.md`, and `docs/SECURITY.md`.
- [x] **Local Python 3.12, PostgreSQL & Compose Verification:**
  - `ruff check .` & `ruff format --check .` passed (`50` files formatted).
  - Unit/SQLite `pytest -v` passed (`60 passed, 3 skipped` when `TEST_POSTGRES_URL` unset).
  - Real PostgreSQL 16 integration `pytest -v backend/tests/test_postgres_integration.py` passed (`3 passed`: Alembic `upgrade head`, DB unique/check constraints, session/expired-session cascades, and concurrent `FOR UPDATE` quota + duplicate upload atomicity).
  - `pip-audit -r requirements-dev.txt` passed (`No known vulnerabilities found`).
  - Full Docker Compose smoke check (`postgres:16-alpine` + `qdrant:v1.13.4` + `backend`) passed (`alembic upgrade head`, `GET /health` `200`, `GET /ready` `200`).

---

## Next Milestone: P1B — Embeddings & Hybrid Retrieval (`feature/p1b-embeddings-hybrid-retrieval`)

- [ ] Modular `EmbeddingProvider` + `FastEmbed` (`BAAI/bge-small-en-v1.5`, 384d CPU ONNX) + deterministic fake provider for CI.
- [ ] Qdrant vector store abstraction (`in-memory`, local Compose, remote URL+API key) + compatibility validation + payload indexes.
- [ ] Alembic migration extending lifecycle (`uploaded -> parsing -> parsed -> indexing -> ready | failed`) + outbox/cleanup consistency.
- [ ] `POST /api/v1/documents/{document_id}/index` + dense, BM25, and hybrid RRF retrieval (`POST /api/v1/retrieval/search`).
- [ ] Extended synthetic corpus (~28-question dev/held-out benchmark), reproducible CLI eval runner, real FastEmbed + Postgres + Qdrant tests, and `docs/EVALUATION.md` / `docs/INTERVIEW_GUIDE.md`.
