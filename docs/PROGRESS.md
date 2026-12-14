# Project Progress — TutorGPT (`tutor-gpt-rag`)

**Current Phase:** P0 Merged — Starting **P1A: Secure Document Ingestion**  
**Merged PR #1 (`main`):** [`9f601d6`](https://github.com/Arulpathi/tutor-gpt-rag/commit/9f601d6f96b191edcdcc7dfc377ac76ee68973ec) ([CI Run `49356403916`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49356403916))  
**Original Repo Status:** `Arulpathi/TutorGPT` verified `PRIVATE` (`forkCount: 0`, `stargazerCount: 0`)

---

## Completed Milestones

### P0 — Clean Foundation & Backend Skeleton (Merged)

- [x] **Privacy Remediation:** Verified `Arulpathi/TutorGPT` visibility changed to `PRIVATE`; zero legacy history, datasets, or sensitive audit identifiers copied into `tutor-gpt-rag`.
- [x] **Clean Private Repository:** Initialized `Arulpathi/tutor-gpt-rag` (`PRIVATE`) with GitHub noreply commit metadata.
- [x] **Dependency & Licensing Review:** Verified PyPI metadata licenses (`pypdf` BSD-3-Clause + `pdfplumber` MIT selected over `PyMuPDF` AGPL-3.0); deferred final repository `LICENSE` selection pending final review.
- [x] **Backend Skeleton (`backend/app/`):**
  - Modular package boundaries: `core/`, `api/routes/`, `schemas/`, `ingestion/`, `storage/`, `rag/`, `providers/`.
  - `Settings` validation (`config.py`) with `postgres://` / `postgresql://` -> `postgresql+psycopg://` normalization, defense-in-depth redacting JSON logging (`logging.py`), and sanitized error envelopes with server-side `request.state.request_id` (`errors.py`, `main.py`).
  - Non-blocking `GET /health` and `GET /ready` with bounded timeouts and lifespan-managed SQLAlchemy `Engine`.
- [x] **DevOps, Tests & CI:** `Dockerfile` (`python:3.12-slim` non-root, `--no-access-log`), localhost-bound `docker-compose.yml` (PostgreSQL host `5433` -> `5432`, Qdrant `6333`), `23` passing tests, Ruff, `pip-audit`, and Compose readiness verified.

---

## Next Milestone: P1A — Secure Document Ingestion (`feature/p1a-document-ingestion`)

- [ ] Anonymous session credentials (server-issued token hashes, expiry, ownership checks, rate limits).
- [ ] PostgreSQL + SQLAlchemy + Alembic migrations (`sessions`, `documents`, `document_chunks`).
- [ ] Secure digital PDF upload (`pypdf`), streaming/bounded reads, isolated cancellable parser subprocess with timeout, and scanned/OCR-required detection.
- [ ] Deterministic token-aware page chunking (384 tokens, 64 overlap, BGE tokenizer compatible, no cross-page splitting).
- [ ] Synthetic PDF test corpus + deterministic & real PostgreSQL integration tests + `docs/API.md`.
