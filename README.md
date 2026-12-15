# TutorGPT — Citation-Grounded AI Document Intelligence

> **Current Status:** **P1B Complete (Pending Review) — Embeddings, Qdrant Vector Indexing, Dense / BM25 / Hybrid RRF Retrieval & Reproducible Benchmark**  
> Groq LLM answer synthesis & streaming (**P1C**), Next.js TypeScript frontend (**P2–P3**), optional post-V1 OCR (`pytesseract`) & DOCX/Markdown ingestion, and live deployment are **not yet implemented**. `POST /api/v1/retrieval/search` returns ranked, PostgreSQL-revalidated evidence chunks without natural-language generation.

---

## Project Origin & Attribution

`tutor-gpt-rag` is a clean-room engineering reconstruction inspired by the original **TutorGPT** academic project concept, built from scratch with production Python backend, RAG, security, evaluation, and CI/CD engineering practices.

- **Original Academic Project Concept Authors:** Arulpathi A, Sharan, Shiva Aravindasamy, Sharan S, and Vaikunt Ramakrishnan.
- **Clean-Room Engineering Reconstruction:** Arulpathi A (independently authored P0–P3 implementation; no original code, datasets, or Git history were copied from the original academic repository).
- **Ownership & Licensing Status:** No final open-source license has been selected yet; repository licensing remains pending final dependency and ownership review.

---

## Implemented (P0–P1B) vs. Planned (P1C–P3)

- **Implemented in P0 + P1A + P1B:**
  - FastAPI modular monolith (`backend/app/main.py`, v`0.3.0`) with zero model downloads or network calls at import time
  - Non-blocking `GET /health` and `GET /ready` with bounded PostgreSQL + Qdrant readiness probes
  - Anonymous server-issued sessions (`POST/GET/DELETE /api/v1/sessions`), HMAC-SHA256 token hashing, periodic session purge & stale-job recovery, `HttpOnly` + `SameSite=Lax` cookies, and `Origin`/`Sec-Fetch-Site`/`X-CSRF-Token` enforcement
  - PostgreSQL 16 + SQLAlchemy 2.x + Alembic migrations (`0001`, `0002`) for `sessions`, `documents`, `document_chunks`, and durable `vector_cleanup_outbox`
  - Secure digital PDF upload (`POST/GET/DELETE /api/v1/documents`, `GET /api/v1/documents/{id}/chunks`) with early ASGI multipart limit, isolated killable `pypdf` subprocess parsing, scanned/OCR-required detection, and deterministic page-aware `BAAI/bge-small-en-v1.5` WordPiece chunking (`384` tokens, `64` overlap)
  - Modular `EmbeddingProvider` (`FastEmbed` CPU ONNX `BAAI/bge-small-en-v1.5` 384d + `FakeEmbeddingProvider` for offline CI)
  - Qdrant vector indexing (`POST /api/v1/documents/{id}/index`, `indexing -> ready | failed`), collection compatibility validation, minimal metadata payload (no raw text duplicated in Qdrant), and transactional `vector_cleanup_outbox` reconciliation
  - Scoped Dense, code-preserving Okapi BM25, and Hybrid Reciprocal Rank Fusion (`k=60`, `20` candidates -> top `5`) via `POST /api/v1/retrieval/search` with authoritative PostgreSQL revalidation
  - Synthetic 4-PDF corpus (`data/samples/`), 28-query dev/held-out benchmark (`eval/benchmark_dataset.json`), and reproducible CLI runner (`eval/run_retrieval_eval.py`)
- **Planned (Not Yet Implemented):**
  - **P1C:** Groq LLM provider abstraction, context token budgeting, strict citation verification, and insufficient-evidence refusal
  - **P2–P3:** Next.js App Router + TypeScript + Tailwind UI, optional post-V1 OCR (`pytesseract`) & DOCX/Markdown support, and verified free-tier deployment

---

## Local Setup & Commands

### Docker Compose (Recommended — Backend + PostgreSQL 16 + Qdrant)

```bash
docker compose up --build
```

- Backend API & OpenAPI docs: `http://127.0.0.1:8000/docs`
- PostgreSQL bound to `127.0.0.1:5433` (`POSTGRES_HOST_PORT` configurable; internal Compose port `5432`)
- Qdrant bound to `127.0.0.1:6333`

### Windows PowerShell Local Setup (Python 3.12+)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
Copy-Item .env.example .env

# Run migrations against PostgreSQL on localhost:5433
$env:DATABASE_URL = "postgresql+psycopg://tutorgpt:tutorgpt_local_dev@127.0.0.1:5433/tutorgpt"
alembic upgrade head

uvicorn backend.app.main:app --reload --port 8000
```

### Verification, Integration & Benchmark Commands

```powershell
# Lint, format, unit/in-memory integration tests, and CVE audit
ruff check .
ruff format --check .
pytest -v
pip-audit -r requirements-dev.txt

# Run including real PostgreSQL 16 + real Qdrant server integration tests
$env:TEST_POSTGRES_URL = "postgresql://tutorgpt:tutorgpt_local_dev@127.0.0.1:5433/tutorgpt"
$env:TEST_QDRANT_URL = "http://127.0.0.1:6333"
pytest -v

# Reproducible FastEmbed (BAAI/bge-small-en-v1.5) retrieval benchmark
python -m eval.run_retrieval_eval --provider fastembed --split all --qdrant-mode memory

# Regenerate synthetic test corpus
python scripts/generate_synthetic_corpus.py
```

See [docs/API.md](docs/API.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/SECURITY.md](docs/SECURITY.md), [docs/EVALUATION.md](docs/EVALUATION.md), [docs/INTERVIEW_GUIDE.md](docs/INTERVIEW_GUIDE.md), and [docs/PROGRESS.md](docs/PROGRESS.md).
