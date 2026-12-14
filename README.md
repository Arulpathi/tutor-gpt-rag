# TutorGPT — Citation-Grounded AI Document Intelligence

> **Current Status:** **P0 Foundation (Backend Skeleton, Configuration, Docker & CI)**  
> This repository contains the P0 backend skeleton (`GET /health`, `GET /ready`, validated settings, structured redacting logging, sanitized error envelopes, Docker packaging, and CI). Document ingestion, Qdrant vector indexing, hybrid RAG retrieval, evaluation benchmarks, and the Next.js frontend are planned for **P1–P3** and are **not yet implemented**.

---

## Project Origin & Attribution

`tutor-gpt-rag` is a clean-room engineering reconstruction inspired by the original **TutorGPT** academic project concept, built from scratch with production Python backend, RAG, security, evaluation, and CI/CD engineering practices.

- **Original Academic Project Concept Authors:** Arulpathi A, Sharan, Shiva Aravindasamy, Sharan S, and Vaikunt Ramakrishnan.
- **Clean-Room Engineering Reconstruction:** Arulpathi A (independently authored P0–P3 implementation; no original code, datasets, or Git history were copied from the original academic repository).
- **Ownership & Licensing Status:** No final open-source license has been selected yet; repository licensing remains pending final dependency and ownership review.

---

## Implemented (P0) vs. Planned (P1–P3)

- **Implemented in P0:**
  - FastAPI application factory (`backend/app/main.py`) with zero model downloads or network calls at import time
  - Non-blocking `GET /health` (liveness) and `GET /ready` (readiness) with bounded DB and Qdrant probes
  - Validated `Settings` (`pydantic-settings`) including `postgres://` / `postgresql://` -> `postgresql+psycopg://` normalization
  - Server-generated `request.state.request_id`, structured JSON logging, and sanitized `422`/`500` error envelopes
  - Non-root Python 3.12 `Dockerfile`, localhost-bound `docker-compose.yml` (PostgreSQL host port `5433` -> internal `5432`, Qdrant `6333`), and GitHub Actions CI
- **Planned (Not Yet Implemented):**
  - **P1A:** Anonymous session credentials, PostgreSQL/Alembic schema, secure digital PDF upload & parsing (`pypdf` / `pdfplumber`), and page-aware chunking
  - **P1B:** `fastembed` (`BAAI/bge-small-en-v1.5`), Qdrant indexing, dense + BM25 + RRF retrieval, and Groq citation-grounded generation
  - **P2–P3:** 28-question synthetic golden evaluation suite, Next.js App Router + TypeScript + Tailwind UI, and free-tier deployment verification

---

## Approved Target Architecture

| Layer | Technology | Role |
| :--- | :--- | :--- |
| **Backend API** | Python 3.12, FastAPI, Pydantic v2 | Modular monolith (`api`, `ingestion`, `storage`, `rag`, `providers`, `schemas`, `core`) |
| **Metadata Persistence** | SQLAlchemy, Alembic, PostgreSQL (SQLite for lightweight tests) | Document lifecycle, session ownership, and conversation state |
| **Vector Store & Embeddings** | Qdrant + FastEmbed (`BAAI/bge-small-en-v1.5`) | Payload-isolated semantic retrieval (planned P1) |
| **Retrieval & Generation** | Custom Python RAG (Dense + BM25 + RRF), Groq primary LLM | Citation-grounded answers with insufficient-evidence refusal (planned P1) |
| **Document Parsing** | `pypdf` (BSD-3-Clause) + `pdfplumber` (MIT) + `python-docx` (MIT) | Digital PDF vertical slice first; Tesseract OCR in post-V1 phase |
| **Frontend UI** | Next.js (App Router), TypeScript, Tailwind CSS | Document library, chat, and citation evidence viewer (planned P2) |
| **DevOps & Quality** | Docker, Docker Compose, GitHub Actions, Ruff, pytest, pip-audit | Reproducible builds, linting, automated tests, and CVE checks |

---

## Repository Structure (P0)

```text
tutor-gpt-rag/
├── backend/
│   ├── app/
│   │   ├── api/routes/health.py      # GET /health and GET /ready
│   │   ├── core/                     # Settings validation, redacting JSON logging, error handlers
│   │   ├── ingestion/                # Planned P1: validation, parsing, page-aware chunking
│   │   ├── providers/                # Planned P1: FastEmbed & Groq provider abstractions
│   │   ├── rag/                      # Planned P1: dense/BM25 RRF retrieval & citation checks
│   │   ├── schemas/                  # Pydantic v2 response/error contracts
│   │   ├── storage/                  # Planned P1: SQLAlchemy models & Qdrant store
│   │   └── main.py                   # FastAPI app factory (zero network/model calls on import)
│   └── tests/                        # Deterministic P0 startup, config, health & error tests
├── docs/
│   ├── ARCHITECTURE.md
│   ├── SECURITY.md
│   └── PROGRESS.md
├── .github/workflows/ci.yml
├── Dockerfile
├── docker-compose.yml
├── pyproject.toml
├── requirements.txt
├── requirements-dev.txt
└── .env.example
```

---

## Local Setup (P0 Backend Skeleton)

### Option 1: Docker (Python 3.12)

```bash
docker build -t tutor-gpt-rag:local .
docker run --rm -p 8000:8000 tutor-gpt-rag:local
```

Or start backend + PostgreSQL + Qdrant together:

```bash
docker compose up --build
```

### Option 2: Local Python 3.12 Virtual Environment

```bash
python3.12 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
uvicorn backend.app.main:app --reload --port 8000
```

### Endpoints Available in P0

- `GET /health` — Process liveness probe (`200 OK`, zero external dependency calls).
- `GET /ready` — Readiness probe validating configuration and optional enabled backing services (`READINESS_CHECK_DB`, `READINESS_CHECK_QDRANT`), returning `200 ready` or `503 not_ready`.

### Verification Commands

```bash
ruff check .
ruff format --check .
pytest -v
pip-audit -r requirements-dev.txt
```
