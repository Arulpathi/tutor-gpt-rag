# TutorGPT — Citation-Grounded AI Document Intelligence

> **Current Status:** **P0–P6 deployed with multilingual reliability corrections (PR #15–#17). Final personal acceptance is pending.**  
> **Live public site:** [TutorGPT](https://tutorgpt-tawny.vercel.app/) → [Render Free backend](https://tutorgpt-backend.onrender.com) (Singapore, 512 MiB RAM) + Neon Free PostgreSQL / pgvector with the production pgvector adapter. Demo, personal PDF workspaces and General Chat are available; no paid plan is required for the tested portfolio workload.  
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

## Implementation history and rollout milestones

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
- **Implemented and deployed in P4 (PR #10):**
  - **Dual Server-Enforced Workspace Modes (`sessions.mode` = `'demo' | 'personal'`):** `GET /api/v1/sessions/capabilities` advertises active mode support (`PUBLIC_DEMO_ONLY_MODE=true` + `PERSONAL_WORKSPACE_ENABLED=false` stays locked to synthetic demo in production until enabled). `Explore Demo` retains the curated 4-PDF synthetic SHA-256 allowlist (`403 PUBLIC_SYNTHETIC_DEMO_ONLY` on arbitrary PDFs even when personal mode is enabled); `Study My Documents` enforces `2` PDFs / session, `2 MiB` / PDF, `4 MiB` total storage, `20` pages / PDF, `40` chunks / PDF, `2`-hour session expiry (`7200s`), `5` persisted AI questions (`ai_questions_used`), and `1` concurrent ingestion / indexing slot (initial conservative production profile; always clamped against stricter global settings).
  - **Restart-Resistant PostgreSQL Global Budgets (Alembic `0005_p4_workspace_modes`):** Adds `sessions.mode`, `sessions.ai_questions_used`, and `global_budget_windows` table (`FOR UPDATE` row-locked windowed counters in `backend/app/storage/budgets.py`) for `global:personal_sessions` (`20/hr`), `global:ingestions` (`30/hr`), and `global:outbound_llm`, preventing session-churn bypass across process restarts (`429` + `Retry-After`).
  - **Usability & Privacy Upgrades:** Dual landing cards (`Explore Demo` vs. `Study My Documents`), dynamic personal quota + 2-hour temporary expiry & confidentiality notices (`ConsentDialog`, `DocumentLibrary`), failed-upload retry controls, no-indexed-document onboarding state, `AI Questions: used/max` badge with live `["session"]` cache invalidation, and `512 MiB / 0.1 CPU` container validation (`481.81 MiB` peak, `OOMKilled=false`, `422`/`429`/`503` limits verified).
- **P4.1 profile and optional post-V1 scope (historical rollout notes):**
  - P4.1 production profile in [`render.yaml`](render.yaml): 4 PDFs, 3 MiB each, 30 pages/60 chunks per document, 12 MiB session storage, 10 AI questions, and 6-hour new sessions. Existing session expiration timestamps are not extended.
  - P4.1 adds a single caller-budgeted JSON-object recovery for rejected Groq strict-output requests, retaining local schema and quote verification. Shared persistent outbound budgets are 30 attempts/hour, 60 attempts/day, 6 attempts/minute; retries count, and budget denial before transmission does not spend a session question.
  - Capacity gate: [`.github/workflows/p41-capacity.yml`](.github/workflows/p41-capacity.yml) validates 4 maximum-page synthetic PDFs, 240 chunks, 10 questions, quota/backpressure enforcement, each indexing operation under 120s, and at least 64 MiB memory headroom under 512 MiB/0.1 CPU. Uses fake LLM, not live Groq. Pass is required before deploying larger limits; a representative workload is not proof against every possible PDF.
  - Optional post-V1 OCR (`pytesseract`) and DOCX / Markdown ingestion

---

## Application screenshots

**Current production workspace (17 December 2026)**

| Ask PDFs | General Chat |
| :---: | :---: |
| ![Personal PDF workspace](docs/screenshots/p6-pdf-workspace-live.jpg) | ![General chat workspace](docs/screenshots/p6-general-chat-live.jpg) |

**Earlier local full-stack screenshots (P4)**

| Desktop Landing (`1440x900`) | Desktop Demo & Evidence Drawer (`1440x900`) | Personal PDFs Workspace (`1440x900`) | Mobile Workspace (`390x844`) |
| :---: | :---: | :---: | :---: |
| ![Landing desktop](docs/screenshots/landing-desktop.png) | ![Workspace desktop](docs/screenshots/workspace-desktop.png) | ![Personal workspace desktop](docs/screenshots/personal-workspace-desktop.png) | ![Workspace mobile](docs/screenshots/workspace-mobile.png) |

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

## P5 — General AI and study tools

Use **General Chat** without a PDF, or **Ask PDFs** for citation-validated RAG. General and document chats are separate immutable conversation modes; general requests cannot include documents and only their own recent conversation messages are sent to external AI. Separate consent covers Cloudflare Workers AI and optional Groq fallback. No live web search is provided.

- General chat: 30 attempted AI turns per session; no AI call for standalone greetings. PDF chat: 20 questions in the production personal workspace.
- Cloudflare: fixed Gemma 4 26B A4B model, Workers Free only. Set `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` as server-only Render environment values. Never commit them. No paid plan or prepaid credits needed. Daily app caps: 120 attempts and 7,500 estimated neurons (whichever is exhausted first), with a six-per-minute cap. Provider limits may be lower; verify the active account's free plan and model eligibility before enabling.
- The opt-in Groq fallback admits at most 10 general attempts per rolling day and also consumes the existing shared Groq limits. No automatic general fallback for RAG answers. Every external attempt is budgeted before transmission, including failures.
- Study-tools shortcuts generate grounded notes, flashcards and practice questions through the existing RAG verification path. Export an answer as Markdown using its Export button.
- Apply Alembic `0006_p5_general_chat` before deploying the new backend; existing conversations remain document chats, and existing document question counters are retained. Test on a Neon branch first. Downgrade refuses to relabel general histories as grounded content.

### P6 — Conversational study experience

- The same isolated guest workspace supports general chat and cited PDF Q&A.
- General AI streams model content through the same-origin bounded NDJSON proxy. A terminal event is the persisted answer; failed provider partials are reset before fallback. PDF Q&A emits progress only and withholds generated prose until citation validation succeeds.
- Select automatic, English, Tamil or Hindi answers. In PDF mode retrieval runs on the original query; cited quotations always stay in the source language. Ask in the source language for best retrieval.
- Study notes and summaries, explicit Q/A flashcards, self-assessed practice quizzes, chat search, Markdown conversation export, and responsive light/dark UI. Practice uses generated answer text and requires no additional provider calls.
- Guest expiry and server-wide/per-session request budgets remain unchanged; exports are local files, not cloud accounts or server-side persistent history.
- No new database migration, paid infrastructure, or provider credentials are required for this release.
- Saved chats are opt-in, password-encrypted local profiles on one browser. Saved copies persist independently of the guest session until explicitly removed or site data is cleared.


### Production verification — 17 December 2026

- Release `9a2d36ee13021b1f5749bb55df4b760afba6a1ac` (PR #17) is live on Render Free and Vercel. [Post-merge CI](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/50106823627) passed all six jobs, including Docker health, backend tests, PostgreSQL/Qdrant and pgvector integration, dependency audit, frontend checks, and real browser E2E.
- Public same-origin health returned HTTP 200 with configuration, database and pgvector ready. A synthetic Project Planning PDF uploaded and indexed successfully; the same English question produced valid Tamil and Hindi answers with one verified citation each and one actual Groq request per language. The isolated test session was deleted. These two checks are smoke tests, not a broad multilingual evaluation.
- PDF mode automatically narrows retrieval if the question uniquely names an indexed PDF and no explicit selection is active. Manual selection takes priority. Standalone multilingual greetings are handled locally. Tamil and Hindi generation checks the selected script; repair is bounded by the existing provider-attempt budget. Unverifiable translated quotations trigger safe original excerpts when fallback is enabled.
- Current personal profile: 4 PDFs, 3 MiB each, 12 MiB total, 30 pages and 60 chunks per PDF, six-hour temporary session, 20 document-chat questions and 30 general-chat attempted AI turns per session. Shared Groq caps: 6 attempts/minute, 30/hour, 60/day. Providers can enforce lower limits; no unlimited free inference is promised.
- Remaining acceptance: verify real nonconfidential user PDFs in an actual browser session. Repository remains private; no license or visibility change is included. Existing evaluation artifacts preserve their original scope and metrics.
