# TutorGPT — Citation-Grounded AI Document Intelligence

> **Current Status:** **P0 Foundation (Backend Skeleton, Configuration, Docker & CI)**  
> This repository contains the P0 backend skeleton (`GET /health`, `GET /ready`, validated settings, structured redacting logging, sanitized error envelopes, Docker packaging, and CI). Document ingestion, Qdrant vector indexing, hybrid RAG retrieval, evaluation benchmarks, and the Next.js frontend are planned for **P1–P3** and are **not yet implemented**.

---

## Project Origin & Attribution

`tutor-gpt-rag` is a clean-room engineering reconstruction of the original **TutorGPT** academic project concept, built from scratch with production Python backend, RAG, security, evaluation, and CI/CD practices.

- **Original Academic Concept Authors:** Arulpathi A, Sharan, Shiva Aravindasamy, Sharan S, and Vaikunt Ramakrishnan.
- **Clean-Room Engineering Reconstruction:** Arulpathi A (new codebase, modular FastAPI architecture, custom RAG pipeline, security controls, evaluation harness, and Next.js frontend).
- **Ownership & Licensing Status:** No final open-source license has been selected yet; repository licensing remains pending final dependency and ownership review.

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
