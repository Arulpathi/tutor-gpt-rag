# TutorGPT — Citation-Grounded AI Document Intelligence

> **Current Status:** **P1A Complete (Pending Review) — Sessions, PostgreSQL/Alembic Metadata & Secure Digital PDF Ingestion**  
> Vector embeddings (`fastembed`), Qdrant indexing, hybrid retrieval, Groq citation-grounded generation (**P1B**), RAG evaluation benchmarks (**P2**), OCR/DOCX extensions, and the Next.js frontend (**P2–P3**) are **not yet implemented**.

---

## Project Origin & Attribution

`tutor-gpt-rag` is a clean-room engineering reconstruction inspired by the original **TutorGPT** academic project concept, built from scratch with production Python backend, RAG, security, evaluation, and CI/CD engineering practices.

- **Original Academic Project Concept Authors:** Arulpathi A, Sharan, Shiva Aravindasamy, Sharan S, and Vaikunt Ramakrishnan.
- **Clean-Room Engineering Reconstruction:** Arulpathi A (independently authored P0–P3 implementation; no original code, datasets, or Git history were copied from the original academic repository).
- **Ownership & Licensing Status:** No final open-source license has been selected yet; repository licensing remains pending final dependency and ownership review.

---

## Implemented (P0 + P1A) vs. Planned (P1B–P3)

- **Implemented in P0 + P1A:**
  - FastAPI modular monolith (`backend/app/main.py`) with zero model downloads or network calls at import time
  - Non-blocking `GET /health` and `GET /ready` with bounded DB/Qdrant probes
  - Anonymous server-issued session credentials (`POST/GET/DELETE /api/v1/sessions`), HMAC-SHA256 token hashing, session expiry & purge, `HttpOnly` + `SameSite` cookies, and `Origin`/`X-CSRF-Token` checks
  - PostgreSQL + SQLAlchemy 2.x + Alembic schema (`sessions`, `documents`, `document_chunks`) with UUID keys, `ON DELETE CASCADE`, and session-scoped content-hash deduplication
  - Secure digital PDF upload (`POST/GET/DELETE /api/v1/documents`, `GET /api/v1/documents/{id}/chunks`) with early ASGI multipart size limit, streaming temp writes + guaranteed cleanup, subprocess-isolated `pypdf` parsing with hard process-kill timeout, scanned/OCR-required detection, and deterministic page-aware `BAAI/bge-small-en-v1.5` token chunking (`384` tokens, `64` overlap)
  - Synthetic digital PDF corpus (`data/samples/`) generated reproducibly via `scripts/generate_synthetic_corpus.py`
- **Planned (Not Yet Implemented):**
  - **P1B:** `fastembed` (`BAAI/bge-small-en-v1.5`), Qdrant indexing (`indexing -> ready`), dense + BM25 + RRF retrieval, and Groq citation-grounded generation
  - **P2–P3:** 28-question synthetic golden evaluation suite, Next.js App Router + TypeScript + Tailwind UI, optional post-V1 OCR (`pytesseract`) / DOCX, and free-tier deployment verification

---

## Local Setup & Commands

### Docker Compose (Recommended — Backend + PostgreSQL 16 + Qdrant)

```bash
docker compose up --build
```

- Backend API & OpenAPI docs: `http://127.0.0.1:8000/docs`
- PostgreSQL bound to localhost port `5433` (`POSTGRES_HOST_PORT` configurable; internal Compose port `5432`)
- Qdrant bound to localhost port `6333`

### Windows PowerShell Local Setup (Python 3.12+)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
Copy-Item .env.example .env

# Optional: run migrations against local PostgreSQL on port 5433
$env:DATABASE_URL = "postgresql+psycopg://tutorgpt:tutorgpt_local_dev@127.0.0.1:5433/tutorgpt"
alembic upgrade head

uvicorn backend.app.main:app --reload --port 8000
```

### Verification & Migration Commands

```bash
# Lint, format, unit + SQLite integration tests, and CVE audit
ruff check .
ruff format --check .
pytest -v
pip-audit -r requirements-dev.txt

# Run including real PostgreSQL integration tests
TEST_POSTGRES_URL=postgresql://tutorgpt:tutorgpt_local_dev@127.0.0.1:5433/tutorgpt pytest -v

# Regenerate synthetic test corpus
python scripts/generate_synthetic_corpus.py
```

See [docs/API.md](docs/API.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/SECURITY.md](docs/SECURITY.md), and [docs/PROGRESS.md](docs/PROGRESS.md) for detailed specifications.
