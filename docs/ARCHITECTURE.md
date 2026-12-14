# Architecture — TutorGPT (`tutor-gpt-rag`)

## 1. Architectural Style

TutorGPT is designed as a **modular monolith Python backend** paired with a **Next.js TypeScript frontend**, avoiding unnecessary microservices, distributed task queues (Celery/Redis), or orchestration frameworks (LangChain/LlamaIndex/LangGraph).

### Module Boundaries (`backend/app/`)

| Package | Responsibility | P0 State |
| :--- | :--- | :--- |
| `core/` | Environment settings validation (`config.py`), redacting JSON logging (`logging.py`), sanitized global exception handlers (`errors.py`) | Implemented |
| `api/routes/` | FastAPI HTTP routers (`health.py` in P0; `documents.py`, `chat.py`, `sessions.py` in P1) | `/health`, `/ready` implemented |
| `schemas/` | Pydantic v2 request/response and error contracts | `health.py`, `errors.py` implemented |
| `ingestion/` | Upload magic-byte/size validation, PDF/DOCX/TXT extraction, page-aware chunking | Package stub (P1) |
| `storage/` | SQLAlchemy/Alembic metadata models, session credentials, Qdrant collection client | Package stub (P1) |
| `rag/` | Dense + BM25 + RRF retrieval, context token budgeting, citation verification, refusal | Package stub (P1) |
| `providers/` | FastEmbed (`BAAI/bge-small-en-v1.5`) and Groq LLM client abstraction | Package stub (P1) |

### Startup & Readiness Guarantees

- **Zero Import Side Effects:** Importing `backend.app.main` performs zero model downloads, zero database connections, and zero external API calls.
- **Liveness vs. Readiness:**
  - `GET /health` verifies process liveness only (`200 OK`).
  - `GET /ready` checks configuration integrity and enabled backing dependencies (`database` via `SELECT 1`, `qdrant` via `/readyz` with a 2.0s timeout), returning `503 Service Unavailable` when an enabled dependency is down.

---

## 2. Dependency Licensing Review

Before implementing P1 document parsing, core and planned dependencies were verified directly against PyPI package metadata (`license_expression`, `license`, and Trove classifiers):

| Candidate / Package | Verified PyPI License | Decision | Rationale |
| :--- | :--- | :--- | :--- |
| **PyMuPDF (`fitz`)** | **Dual Licensed (`AGPL-3.0` or Artifex Commercial)** | **Rejected** | AGPL-3.0 requires source disclosure over network interaction unless a commercial Artifex license is purchased. |
| **`pypdf`** | **BSD-3-Clause** | **Selected (Primary PDF)** | Permissive license, pure Python, fast digital text & page extraction with no copyleft obligation. |
| **`pdfplumber`** | **MIT** (`pdfminer.six`: **MIT**) | **Selected (Table/Layout Fallback)** | Permissive MIT license; strong table/coordinate extraction only if justified by measured `pypdf` failures. |
| **`python-docx`** | **MIT** | **Planned (Post-V1 DOCX)** | Permissive license for post-vertical-slice DOCX support. |
| **`pytesseract` + Tesseract OCR** | **Apache-2.0** | **Deferred (Post-V1 OCR)** | Permissive license; added only after the digital PDF vertical slice is verified. |
| **`fastapi` / `pydantic` / `pydantic-settings` / `SQLAlchemy` / `alembic` / `pytest` / `ruff`** | **MIT** | **Selected** | Permissive, industry-standard Python backend and testing stack. |
| **`uvicorn` / `httpx`** | **BSD-3-Clause** | **Selected** | Permissive ASGI server and HTTP client stack. |
| **`fastembed` / `qdrant-client` / `rank-bm25` / `groq` / `pip-audit`** | **Apache-2.0** | **Selected / Planned (P1)** | Permissive licensing, lightweight CPU ONNX inference without PyTorch bloat. |
| **`psycopg` / `psycopg-binary`** | **LGPL-3.0-only** | **Selected** | Standard PostgreSQL v3 driver; dynamically imported Python database adapter without AGPL network-copyleft triggers. |

> **Repository License:** No final OSS `LICENSE` file is committed during P0; final license selection awaits ownership and full dependency review.

---

## 3. Seven-Day Vertical-Slice Execution Plan

1. **P0 (Foundation):** Private clean repo, FastAPI skeleton, `/health` & `/ready`, settings validation, redacting logging, tests, Dockerfile, Compose, GitHub Actions.
2. **P1 (Core Digital PDF Vertical Slice):** Session auth + SQLAlchemy/Alembic + Qdrant + `pypdf`/`pdfplumber` digital PDF ingestion -> page-aware chunking -> `fastembed` (`BAAI/bge-small-en-v1.5`) -> dense baseline + BM25 + RRF -> token-budgeted prompt -> Groq provider -> citation validation & insufficient-evidence refusal.
3. **P2 (Evaluation & Frontend):** 28-question synthetic golden dataset + 4-tier evaluation runner + Next.js App Router / TypeScript / Tailwind UI (Document Library, Chat, Citation Evidence Viewer).
4. **P3 (Hardening, Post-V1 Extensions & Release Review):** Tesseract OCR / DOCX / Markdown / streaming / query rewriting as time permits, free-tier deployment verification, and full documentation.

---

## 4. Planned RAG Evaluation Strategy

- **Golden Corpus:** Synthetic-only corpus (28 curated questions across single-hop, tabular, multi-turn, unanswerable, and prompt-injection/isolation probes) with **held-out questions separated from chunking/retrieval tuning**.
- **Four-Tier Separation:**
  1. Deterministic unit tests (validation, chunking, RRF math, citation checks, redaction).
  2. Mocked integration tests (FastAPI + SQLite + Qdrant `:memory:` + mocked LLM).
  3. Offline retrieval benchmarks (`Recall@k`, `Precision@k`, `MRR@k`, retrieval latency) comparing **dense-only**, **BM25-only**, and **hybrid RRF** on identical evidence labels.
  4. Opt-in live LLM evaluation (`--mode live`) with explicit request/token caps.
- No historical academic metrics are carried forward or fabricated.
