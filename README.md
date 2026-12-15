# TutorGPT — Citation-Grounded AI Document Intelligence

> **Current Status:** **P1C Implemented (Pending Review) — Multi-Turn Conversations, Grounded Groq/Fake LLM Synthesis & Deterministic Citation Verification**  
> Next.js TypeScript frontend (**P2–P3**), optional post-V1 OCR (`pytesseract`) & DOCX/Markdown ingestion, and live deployment are **not yet implemented**. Real Groq live LLM evaluation was **not executed** in this environment because no `GROQ_API_KEY` is configured; deterministic offline generation evaluation and mocked Groq HTTP tests verify all pipeline contracts.

---

## Project Origin & Attribution

`tutor-gpt-rag` is a clean-room engineering reconstruction inspired by the original **TutorGPT** academic project concept, built from scratch with production Python backend, RAG, security, evaluation, and CI/CD engineering practices.

- **Original Academic Project Concept Authors:** Arulpathi A, Sharan, Shiva Aravindasamy, Sharan S, and Vaikunt Ramakrishnan.
- **Clean-Room Engineering Reconstruction:** Arulpathi A (independently authored P0–P3 implementation; no original code, datasets, or Git history were copied from the original academic repository).
- **Ownership & Licensing Status:** No final open-source license has been selected yet; repository licensing remains pending final dependency and ownership review.

---

## Privacy & External Processing Disclosure

- Embeddings (`BAAI/bge-small-en-v1.5` via FastEmbed ONNX) and retrieval (Qdrant + BM25) run **locally**.
- Answer generation with `LLM_PROVIDER=groq` transmits selected retrieved document excerpts, your question, and bounded recent conversation history to **Groq** (`api.groq.com`). Because external inference is used when `LLM_PROVIDER=groq`, **TutorGPT is not a local-only or fully private generation system**—do not upload employer, customer, student PII, or confidential records. `POST /api/v1/chat` enforces an explicit `external_processing_consented=true` gate before outbound Groq transmission.

---

## Implemented (P0–P1C) vs. Planned (P2–P3)

- **Implemented in P0–P1C:**
  - FastAPI modular monolith (`backend/app/main.py`, v`0.4.0`) with zero network calls or weight downloads at import time
  - Anonymous sessions (`POST/GET/DELETE /api/v1/sessions*`), HMAC-SHA256 tokens, `HttpOnly` + `SameSite=Lax` cookies, CSRF & `Origin` checks, periodic purge, and stale-job recovery
  - PostgreSQL 16 + Alembic (`0001`–`0003`) for `sessions`, `documents`, `document_chunks`, `vector_cleanup_outbox`, `conversations`, and `conversation_messages`
  - Isolated `pypdf` ingestion + deterministic `384`/`64`-token page-aware chunking
  - FastEmbed (`BAAI/bge-small-en-v1.5`, pinned HF revision) + Qdrant (`384d` cosine, generation-fenced outbox cleanup, model/version isolation) + Okapi BM25 + Hybrid RRF (`k=60`) via `POST /api/v1/retrieval/search`
  - Modular `LLMProvider` (`GroqLLMProvider` with `openai/gpt-oss-20b` native `json_schema` / JSON mode fallback + `FakeLLMProvider`), conservative model-aware context budgeting (`3,000` evidence tokens, `6` history messages, `700` max output tokens), XML-escaped `<evidence>` prompt boundaries, deterministic ID/quote/PostgreSQL citation validation, explicit insufficient-evidence & retrieval-only fallback states, per-session & global outbound quotas (`zero` refunds), and multi-turn `POST/GET/DELETE /api/v1/conversations*` & `POST /api/v1/chat`
  - Retrieval benchmark (`28` queries) + Grounded generation benchmark (`32` multi-turn/adversarial cases)
- **Planned (Not Yet Implemented):**
  - **P2–P3:** Next.js App Router + TypeScript + Tailwind UI, optional post-V1 OCR / DOCX extensions, and free-tier cloud deployment

---

## Local Setup & Commands

### Docker Compose (Backend + PostgreSQL 16 + Qdrant)

```bash
docker compose up --build
```

- Backend API & OpenAPI docs: `http://127.0.0.1:8000/docs`
- PostgreSQL: `127.0.0.1:5433` | Qdrant: `127.0.0.1:6333`

### Windows PowerShell Verification & Evaluation Commands

```powershell
# Lint, format, unit/in-memory pytest, and CVE audit
ruff check .
ruff format --check .
pytest -v
pip-audit -r requirements-dev.txt

# Real PostgreSQL 16 + Real Qdrant server integration tests
$env:TEST_POSTGRES_URL = "postgresql://tutorgpt:tutorgpt_local_dev@127.0.0.1:5433/tutorgpt"
$env:TEST_QDRANT_URL = "http://127.0.0.1:6333"
pytest -v

# Reproducible Retrieval & Generation Evaluation
python -m eval.run_retrieval_eval --provider fastembed --split all --qdrant-mode memory
python -m eval.run_generation_eval --mode fake --embedding-provider fastembed --split all
# Opt-in live Groq evaluation (requires $env:GROQ_API_KEY):
# python -m eval.run_generation_eval --mode live --embedding-provider fastembed --max-requests 40
```

See [docs/API.md](docs/API.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/SECURITY.md](docs/SECURITY.md), [docs/EVALUATION.md](docs/EVALUATION.md), [docs/INTERVIEW_GUIDE.md](docs/INTERVIEW_GUIDE.md), and [docs/PROGRESS.md](docs/PROGRESS.md).
