# TutorGPT — Citation-Grounded AI Document Intelligence

> **Current Status:** **P0–P3 Core & `PR #6` / `PR #7` Merged on `main`; Cardless Production `pgvector` Adapter Open in PR `#8`**  
> **Live Public URL:** *Pending Final Cloud App Rollout* (Neon Free PostgreSQL `tutorgpt-prod` is provisioned and migrated at `0003_p1c_conversations`, with `pgvector 0.8.7` confirmed available; Private HF Docker Space & Vercel Hobby follow PR `#8` approval per [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) with **`$0` billing and zero credit cards preserved**).  
> **Live Groq Evaluation:** **Measured** (`openai/gpt-oss-20b` + real `FastEmbed`: `1` capability probe + `16` `dev` + `16` untouched `held_out` = `35 / 40` HTTP attempts; held-out `1.000` verified citations, `0.769` lexical / `13/13` human-verified answers, `0` isolation/stale violations — full numbers & failure cases in [`docs/EVALUATION.md`](docs/EVALUATION.md)).  
> **Repository Visibility & License:** `Arulpathi/tutor-gpt-rag` and `Arulpathi/TutorGPT` remain **Private**; no open-source license file has been selected yet pending final ownership/dependency review.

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

## Implemented (P0–P3 Prep) vs. Pending User Secret/Approval Gates

- **Implemented in P0–P1C (Merged to `main`):**
  - FastAPI modular monolith (`backend/app/main.py`, v`0.4.0`) with zero network calls or weight downloads at import time
  - Anonymous sessions (`POST/GET/DELETE /api/v1/sessions*`), HMAC-SHA256 tokens, `HttpOnly` + `SameSite=Lax` cookies, CSRF & `Origin` checks, periodic purge, and stale-job recovery
  - PostgreSQL 16 + Alembic (`0001`–`0003`) for `sessions`, `documents`, `document_chunks`, `vector_cleanup_outbox`, `conversations`, and `conversation_messages`
  - Isolated `pypdf` ingestion + deterministic `384`/`64`-token page-aware chunking
  - FastEmbed (`BAAI/bge-small-en-v1.5`, pinned HF revision) + Qdrant (`384d` cosine, generation-fenced outbox cleanup, model/version isolation) + Okapi BM25 + Hybrid RRF (`k=60`) via `POST /api/v1/retrieval/search`
  - Modular `LLMProvider` (`GroqLLMProvider` with `openai/gpt-oss-20b` native `json_schema` / JSON mode fallback + `FakeLLMProvider`), post-escaping context budgeting, XML-escaped `<evidence>` prompt boundaries, 1-to-1 `{evidence_id, quote}` citation validation against PostgreSQL, pre-attempt/pre-fallback/commit race revalidation, atomic conversation/turn locking, conservative redaction (`SOURCE_DELETED_REDACTED`), and separated fake vs. external HTTP request accounting
  - Retrieval benchmark (`28` queries) + Grounded generation benchmark (`32` multi-turn/adversarial cases)
- **Implemented in P2–P3 Hardening & Cardless Production Stack:**
  - Unified `VectorStore` protocol (`QdrantVectorStore` for Docker Compose / CI + `PgVectorStore` for cardless Neon production via `VECTOR_STORE_PROVIDER=pgvector`, Alembic `0004_p3_pgvector_embeddings`, exact `384d` cosine similarity, composite `(chunk_id, indexing_generation)` PK, foreign-key cascade cleanup, and `/ready` extension + schema validation)
  - Next.js `16.5.1` (`0` production audit vulnerabilities across `571` packages) App Router + strict TypeScript + Tailwind CSS v4 frontend (`frontend/`) with OpenAPI-generated types (`frontend/lib/api/schema.d.ts`), TanStack Query, React Markdown (no `rehype-raw`, external image suppression), native `<dialog>` confirmations, and accessible responsive layouts (`390px` / `768px` / `1440px`)
  - Hardened Same-Origin Next.js Route Handlers (`/api/v1/[...path]`, `/api/health`, `/api/demo`) preserving production `Secure` + `HttpOnly` cookies (never trusting `X-Forwarded-Proto`), aligned Vercel Fluid Compute `maxDuration` (`180s` proxy, `240s` demo init, `150s` health) and upstream timeouts (`95s`/`115s`/`135s`), streaming body/response caps (`4 KB`/`64 KB`/`4.25 MB` & `4 MB`), `Cache-Control: no-store`, `redirect: "manual"`, server-only optional `HF_SPACE_TOKEN` Bearer forwarding (`get_current_session` cookie priority preserved), tracked `frontend/samples/*.pdf` + `outputFileTracingIncludes`, SHA-256 demo deduplication, and fail-closed production invariants (`PROXY_SHARED_SECRET`, `PUBLIC_DEMO_ONLY_MODE=true`)
  - Cookie-first progressive synthetic demo onboarding (`POST /api/demo` `bootstrap` + bounded `"step"` loop driven from PostgreSQL state — zero Vercel process-local reliance), live progress indicator & Resume recovery, PDF upload progress + dynamic limit & public-demo restriction banner (`session.max_upload_bytes`, `session.public_demo_only`), lifecycle badges (`OCR_REQUIRED` clarity), explicit external-processing consent gate, retrieval-only search mode, compact diagnostics, and canonical Citation Evidence Drawer with immediate deletion invalidation
  - Production non-root `frontend/Dockerfile`, UID `1000` `Dockerfile` (pre-baked `Qdrant/bge-small-en-v1.5-onnx-Q` `aa8f8b06`, `MALLOC_ARENA_MAX=2`, `OMP_NUM_THREADS=1`), [`render.yaml`](render.yaml) (`512 MB`/`0.1 CPU` Render Free blueprint), [`deploy/huggingface/README.md`](deploy/huggingface/README.md) + [`frontend/vercel.json`](frontend/vercel.json), committed sanitized [`.env.production.example`](.env.production.example) & [`frontend/.env.production.example`](frontend/.env.production.example), Vitest/RTL tests (`24` tests across `7` files), Playwright mocked UI E2E (`1`), and expanded Playwright real-stack E2E (`1`)
- **Completed in P3 Verification:**
  - Live Groq capability probe (`1` HTTP request) + live `dev` (`17` HTTP requests) + untouched live `held_out` (`17` HTTP requests) totaling `35 / 40` external attempts, plus offline `FakeLLMProvider` harness results saved cleanly in [`eval/results/`](eval/results)
  - Neon Free PostgreSQL (`tutorgpt-prod`, branch `production`) migrated to `0004_p3_pgvector_embeddings (head)` with `pgvector 0.8.7` and zero-compute recovery branch `recovery-pre-0004`
  - Verified `--memory=512m` Docker cgroup telemetry (`PeakMiB=478.89` / `OOMKilled=false` at `1.0 CPU`; `46.67s` cold `/ready`, `PeakMiB=372.86 / 512 MiB`, `2/4 -> 4/4` interrupt/resume, & dual-session concurrency at `0.1 CPU` — see [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md))
- **Remaining Rollout Gates / Post-V1:**
  - Deploy `Vercel Hobby -> Render Free Docker (`render.yaml`) -> Neon PostgreSQL + pgvector -> Groq` (`docs/DEPLOYMENT.md`) after final hosting approval
  - Optional post-V1 OCR (`pytesseract`) and DOCX / Markdown ingestion

---

## Application Screenshots (Captured from Live 4-Service Docker Compose Stack)

| Desktop Landing (`1440x900`) | Desktop Workspace & Evidence Drawer (`1440x900`) | Mobile Workspace (`390x844`) |
| :---: | :---: | :---: |
| ![Landing desktop](docs/screenshots/landing-desktop.png) | ![Workspace desktop](docs/screenshots/workspace-desktop.png) | ![Workspace mobile](docs/screenshots/workspace-mobile.png) |

---

## Local Setup & Commands

### Full-Stack Docker Compose (Frontend + Backend + PostgreSQL 16 + Qdrant)

```bash
docker compose up --build
```

- Web Workspace UI: `http://127.0.0.1:3000`
- Backend API & OpenAPI docs: `http://127.0.0.1:8000/docs`
- PostgreSQL: `127.0.0.1:5433` | Qdrant: `127.0.0.1:6333`
- Note: Default local Compose runs `EMBEDDING_PROVIDER=fastembed` and `LLM_PROVIDER=fake` cleanly with zero external API keys; set `$env:GROQ_API_KEY` + `$env:LLM_PROVIDER="groq"` to test real Groq synthesis locally.

### Frontend Checks (Windows PowerShell)

```powershell
cd frontend
npm ci
npm run typecheck
npm run lint
npm test
npm run build
npx playwright test e2e/mocked-workspace.spec.ts
# With full 4-service Compose stack running at http://127.0.0.1:3000:
# $env:RUN_REAL_E2E="1"; $env:PLAYWRIGHT_SKIP_WEBSERVER="1"; npx playwright test e2e/real-stack.spec.ts
cd ..
```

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

See [docs/API.md](docs/API.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/SECURITY.md](docs/SECURITY.md), [docs/EVALUATION.md](docs/EVALUATION.md), [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md), [docs/INTERVIEW_GUIDE.md](docs/INTERVIEW_GUIDE.md), and [docs/PROGRESS.md](docs/PROGRESS.md).
