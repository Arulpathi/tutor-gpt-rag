# Project Progress — TutorGPT (`tutor-gpt-rag`)

**Current Phase:** P0 — Clean Foundation & Backend Skeleton (PR Open / Pending Review)  
**Active Branch:** `feature/p0-foundation`  
**Original Repo Status:** `Arulpathi/TutorGPT` set to `PRIVATE` (`forkCount: 0`, `stargazerCount: 0`)

---

## Completed in P0

- [x] **Privacy Remediation:** Verified `Arulpathi/TutorGPT` visibility changed to `PRIVATE`; zero legacy history, datasets, or sensitive audit identifiers copied into `tutor-gpt-rag`.
- [x] **Clean Private Repository:** Initialized `Arulpathi/tutor-gpt-rag` (`PRIVATE`) with GitHub noreply commit metadata.
- [x] **Dependency & Licensing Review:** Selected `pypdf` (`BSD-3-Clause`) + `pdfplumber` (`MIT`) over `PyMuPDF` (`AGPL-3.0`) for P1 digital PDF parsing; deferred final OSS `LICENSE` selection until ownership/dependency review completes.
- [x] **Backend Skeleton (`backend/app/`):**
  - Modular package boundaries: `core/`, `api/routes/`, `schemas/`, `ingestion/`, `storage/`, `rag/`, `providers/`.
  - `Settings` validation (`config.py`), redacting JSON logging (`logging.py`), sanitized error envelopes (`errors.py`).
  - `GET /health` (liveness) and `GET /ready` (readiness with optional DB/Qdrant checks).
  - Zero model downloads or external network calls on module import.
- [x] **DevOps & Docs:** `Dockerfile` (Python 3.12 non-root, `--no-access-log`), `docker-compose.yml` (localhost-bound ports, Postgres host `5433` -> `5432`, Qdrant `6333`), `.github/workflows/ci.yml` (`ruff`, `pytest`, `pip-audit`, Docker smoke check), `README.md`, `docs/ARCHITECTURE.md` (PyPI-verified license metadata), `docs/SECURITY.md`.
- [x] **Local Python 3.12 & Compose Verification:**
  - `ruff check .` & `ruff format --check .` passed (`27` files formatted).
  - `pytest -v` passed (`23 passed` across startup isolation, config & Postgres URL normalization, non-blocking `/ready`, server-side `request.state.request_id` correlation on `500`s, Uvicorn logger propagation, and defense-in-depth log redaction).
  - `pip-audit -r requirements-dev.txt` passed (`No known vulnerabilities found`).
  - Full Docker Compose smoke test (`postgres:16-alpine` + `qdrant:v1.13.4` + `backend`) passed: `GET /health` -> `200 ok`, `GET /ready` -> `200 ready` with `database: ok` and `qdrant: ok`.

---

## Next Gate (Awaiting Approval)

- **Review & Merge P0 PR (`feature/p0-foundation` -> `main`):** Do not merge, deploy, or make public until ChatGPT review passes.
- **Next Milestone (P1):** Digital PDF vertical slice (`pypdf`/`pdfplumber` -> page-aware chunking -> `fastembed` -> Qdrant + SQLAlchemy/Alembic -> dense + BM25 + RRF -> Groq + citation validation + session auth).
