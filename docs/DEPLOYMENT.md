# Deployment Architecture & Free-First Hosting Guide — TutorGPT (`tutor-gpt-rag`)

> **Deployment Status:** **P0–P3 Deployed Live on `main` (`https://tutorgpt-tawny.vercel.app/` -> `https://tutorgpt-backend.onrender.com`); P4 Dual Workspace Held Behind Feature Flag Pending PR Review (`$0` Billing Preserved)**  
> Neon Free PostgreSQL (`tutorgpt-prod`, currently at `0004_p3_pgvector_embeddings (head)` with `pgvector 0.8.7`), Render Free Docker Web Service (Singapore, `512 MiB` / `0.1 CPU`), and Vercel Hobby serve the public synthetic-demo deployment on `main` with `PUBLIC_DEMO_ONLY_MODE=true`. Branch `feature/p4-personal-document-workspace` adds `0005_p4_workspace_modes`, server-enforced `demo`/`personal` modes, and persistent PostgreSQL global budgets, **kept disabled by default (`PERSONAL_WORKSPACE_ENABLED=false`) until independent review, database migration `0005`, and env toggle authorization**.

---

## 1. Resource Footprint & Measurement Honesty

| Component | Measured / Documented Footprint | Operational & Resource Sensitivity |
| :--- | :--- | :--- |
| **Next.js `16.5.1` (`frontend/`)** | Node 22 standalone server (`~80–150 MB` RAM) | Stateless BFF proxy; holds `BACKEND_INTERNAL_URL` and server-only `BACKEND_PROXY_SECRET`, bundles `data/samples/` for `/api/demo`, preserves `Secure` + `HttpOnly` cookies in production. |
| **FastAPI (`backend/`)** | Python 3.12 + `FastEmbed` ONNX (`Qdrant/bge-small-en-v1.5-onnx-Q` rev `aa8f8b06`, MIT License: `~67 MB` pre-baked weights). **`1.0 CPU` (`--memory=512m`):** `PeakMiB=478.89` / `CurrentMiB=401.18 MiB` (`OOMKilled=false`). **Final `0.1 CPU` (`--memory=512m` + `Next.js` BFF):** `/api/health -> /ready=46.67s`, cookie bootstrap=`1.0–1.7s`, interrupted `2/4 -> 4/4` resume OK, `PeakMiB=372.86` / `CurrentMiB=352.15 MiB` (`OOMKilled=false`) | Single `--workers 1`, `threads=1`, `FastEmbedEmbeddingProvider._infer_lock`, `MALLOC_ARENA_MAX=2`, `OMP_NUM_THREADS=1`, `MAX_CONCURRENT_INGESTIONS=1`, `MAX_CONCURRENT_INDEXING=1`, lazy `qdrant_client` imports. Two simultaneous demo sessions completed cleanly (`12/12` retrieval `200`, `0` HTTP `500`s) via controlled `503 INGESTION_BUSY` retry backoff. |
| **Neon Free (`PostgreSQL 16 + pgvector`)** | Production authoritative metadata + `VECTOR(384)` embeddings | **Migrated to `0004_p3_pgvector_embeddings (head)`** with `vector 0.8.7` and recovery branch `recovery-pre-0004` (`1 GB` storage, `100 CU-h`, `5-min` sleep, `pg_tls` enabled, `$0`, no card) |
| **Qdrant (`v1.13+`)** | Local Docker Compose / CI `VectorStore` (`VECTOR_STORE_PROVIDER=qdrant`) | Preserved identically via shared `VectorStore` protocol (`VECTOR_STORE_PROVIDER=pgvector` avoids Qdrant Cloud's card verification & `4`-week inactivity deletion in prod) |
| **Groq API (`openai/gpt-oss-20b`)** | External HTTPS OpenAI-compatible JSON Schema endpoint | **Verified free-tier limits:** `30 RPM`, `1,000 RPD`, **`8,000 TPM`**, `200,000 TPD` (organization-wide per model). Protected by explicit consent + `LLM_SERVER_OUTBOUND_LIMIT` + `retrieval_only_fallback`. |

---

## 2. Verified Free-Tier Platform Comparison (Checked Current Docs)

1. **Vercel Hobby Plan (`frontend/` — Recommended Frontend Host)**
   - **Limits:** `$0/month` (strictly non-commercial personal/portfolio use); **hard `4.5 MB` incoming request/response body cap** (`FUNCTION_PAYLOAD_TOO_LARGE` above `4.5 MB`); Fluid Compute duration up to `300s` (`maxDuration` configurable).
   - **Critical Integration Impact:** Because Next.js `/api/v1/documents` proxies multipart PDFs through Vercel Functions, **the local `10 MB` upload cap MUST be reduced to `4 MB` (`MAX_UPLOAD_BYTES=4194304`, `PROXY_MAX_UPLOAD_BYTES=4456448`) when hosting `frontend/` on Vercel Hobby**, OR deploy `/api/demo` public mode via `PUBLIC_DEMO_ONLY_MODE=true`. `DocumentLibrary` reads `session.max_upload_bytes` dynamically so the UI matches backend policy.

2. **Hugging Face Docker Spaces (`cpu-basic` — Paid-Plan Gated as of December 16, 2026)**
   - **Limits & Eligibility Check:** While public `cpu-basic` runs at `$0/hr` (`2 vCPU`, `16 GB RAM`, `48h` inactivity sleep, MIT-licensed BGE weights), current Hugging Face Spaces policy requires a paid **HF PRO (`$9/month`)** or Team/Enterprise subscription to create new compute-backed Docker Spaces or Private Spaces. Provisioning was stopped under our strict cardless constraint; [`deploy/huggingface/README.md`](../deploy/huggingface/README.md) is kept updated (`VECTOR_STORE_PROVIDER=pgvector`, `READINESS_CHECK_QDRANT=false`) if a paid-eligible account is later used.

3. **Render Free Web Service ([`render.yaml`](../render.yaml) — Active Cardless Fallback Backend, `region: singapore`)**
   - **Limits & Region Alignment:** `$0/month`, `512 MB RAM` (zero swap), `0.1 CPU`, `750` free instance hours/month, ephemeral disk, `PORT=10000`, supports private GitHub Docker repos, **spins down after `15 minutes` idle**, configured in `singapore` on Render Free to match Neon `tutorgpt-prod` Singapore.
   - **Real Docker Cgroup Measurements (`--memory=512m --memory-swap=512m`, `pgvector/pgvector:pg16`, 4 synthetic PDFs + concurrent search + chat):**
     - *Baseline `main` (`e54a973`):* `PeakMiB=463.04 MiB` at `1.0 CPU` (`17.34s` cold index); `125.77s` boot at `0.1 CPU` (`--no-healthcheck`; stalled past `90s` under periodic `HEALTHCHECK` Python subprocess contention).
     - *Final Hardened (`chore/render-free-hardening`):* lazy `qdrant_client`, pre-baked `Qdrant/bge-small-en-v1.5-onnx-Q` (`aa8f8b06`), `threads=1`, `_infer_lock` serialized ONNX inference, `MALLOC_ARENA_MAX=2`, `OMP_NUM_THREADS=1`, external `/health` probing only, and `render.yaml` timeouts (`PARSER_TIMEOUT_SECONDS=60`, `INDEXING_TIMEOUT_SECONDS=120`, `STALE_PROCESSING_TIMEOUT_SECONDS=180`, `PGVECTOR_TIMEOUT_SECONDS=15.0`, `RETRIEVAL_TIMEOUT_SECONDS=15.0`). At `1.0 CPU`: `STAGE_READY=7.96s`, `DOC_0` cold index=`7.22s`, `PeakMiB=478.89 / 512 MiB` (`OOMKilled=false`). At **`0.1 CPU` (`Next.js` BFF + progressive `/api/demo`)**: `/api/health -> /ready=46.67s`, session cookie bootstrap=`1.0–1.7s` before uploads/indexing, interrupted `2/4 -> 4/4` session recovery passed cleanly using only the persisted cookie, **two simultaneous demo sessions** completed all `4/4` docs with `12/12` HTTP `200` retrieval bursts (`0` unhandled `500`s; controlled `503 INGESTION_BUSY` retry), `CHAT_STATUS=answered`, and **`PeakMiB=372.86 / 512 MiB`** (`CurrentMiB=352.15 MiB`, `OOMKilled=false`).
   - **Feasibility & Progressive Demo Guarantee:** Because a cold `0.1 CPU` 4-PDF sequential run takes `~270–310s` cumulatively (exceeding Vercel Hobby's `240s` `maxDuration`), `/api/demo` establishes `Set-Cookie` + `csrf_token` in a fast `"bootstrap"` call (`~1–2s` warm / `~47s` cold wake) and executes one bounded upload or index per `"step"` invocation backed solely by PostgreSQL `documents` state — zero Vercel process-local state needed for resume. Operational headroom stays bounded to low-traffic portfolio demos (`MAX_CONCURRENT_INGESTIONS=1`).

4. **Neon Free PostgreSQL**
   - **Limits:** `$0/month`, `1 GB` storage per project, `100 CU-hours/month` (autoscales up to `2 CU`), `5 GB` public egress/month, autoscales to zero after `5 minutes` inactivity (`DB_CONNECT_TIMEOUT_SECONDS=5` handles wake latency cleanly).

5. **Qdrant Cloud Free Cluster**
   - **Limits:** `$0/month`, `1 GB RAM`, `0.5 vCPU`, `4 GB` disk, single node; **automatically suspended after `1 week` of inactivity and permanently deleted after `4 weeks`** if inactive. Never treat Qdrant Cloud Free as an unbacked durable database; PostgreSQL remains source of truth and re-indexing is required if an inactive cluster is purged.

6. **Groq Free-Tier API (`openai/gpt-oss-20b`)**
   - **Limits:** `30 RPM`, `1,000 RPD`, **`8,000 TPM`**, `200,000 TPD` (org-wide per model).
   - **Budgeting Implication:** Default prompt ceiling (`3,000` evidence tokens + `6` history turns + system/schema + `1,200` output tokens headroom for `openai/gpt-oss-20b` reasoning + JSON) uses ~`2,500–4,200` tokens per chat turn, giving an effective ceiling of `~2` full turns/minute on `openai/gpt-oss-20b` under free-tier `8,000 TPM`. Lower `CHAT_EVIDENCE_MAX_TOKENS` (e.g., `2000`) if multi-user concurrent demos trigger `429`.

---

## 3. Public Backend Protection & Production Invariants

- **Strict `APP_ENV=production` Guardrails (`backend/app/core/config.py`):** Production refuses to boot unless `SESSION_SECRET` (`>= 32` chars), `PROXY_SHARED_SECRET` (`>= 24` chars), `SESSION_COOKIE_SECURE=true`, explicit `ALLOWED_ORIGINS` (no `*` or empty list), PostgreSQL `DATABASE_URL` (SQLite disallowed), and active `READINESS_CHECK_DB=true` are set (plus `QDRANT_MODE=remote`, `QDRANT_API_KEY`, and `READINESS_CHECK_QDRANT=true` only when `VECTOR_STORE_PROVIDER=qdrant`).
- **Cardless Cloud Architecture (`Vercel Hobby -> Render Free Docker -> Neon PostgreSQL + pgvector -> Groq`):** On December 16, 2026, Qdrant Cloud's Free Cluster console required adding a payment card and Hugging Face Spaces policy gated new compute-backed/private Docker Spaces behind HF PRO (`$9/month`). To preserve a strictly cardless zero-billing production rollout, production uses **`VECTOR_STORE_PROVIDER=pgvector`** on **Neon Free PostgreSQL** (`tutorgpt-prod`, `pgvector 0.8.7`, Alembic `0004_p3_pgvector_embeddings`) and targets **Render Free Docker Web Service** ([`render.yaml`](../render.yaml), `PORT=10000`, `512 MB` / `0.1 CPU`), while local Docker Compose and CI retain full **Qdrant (`v1.13.4`)** compatibility via `VECTOR_STORE_PROVIDER=qdrant`.
- **Authenticated `/ready` & BFF-to-Backend Secret (`health.py`, `main.py`):** When `VECTOR_STORE_PROVIDER=pgvector`, `/ready` verifies both DB connectivity and active PostgreSQL `vector` extension + `chunk_embeddings` schema (`"pgvector": "ok"`). When `VECTOR_STORE_PROVIDER=qdrant`, `/ready` probes Qdrant `/collections` (with `api-key`). `/api/v1/*` rejects direct unproxied callers lacking matching `X-TutorGPT-Proxy-Secret` (`403 FORBIDDEN_DIRECT_ACCESS`).
- **Proxy Timeouts, Vercel `maxDuration`, Redirect Guards & Service Auth (`frontend/lib/proxy.ts`, `frontend/app/api/**`):** Route lifetimes accommodate Render Free `0.1 CPU` cold-start wake (`69–73s`) and cold-ONNX indexing (`91.5s`): `maxDuration = 180` on `/api/v1/[...path]` (`95s` general / `115s` upload+chat / `135s` indexing), `maxDuration = 240` on `/api/demo` (`105s` upstream / `135s` index timeouts), and `maxDuration = 150` on `/api/health` (`130s` readiness signal) — all within Vercel Hobby Fluid Compute `300s`. All backend `fetch()` calls enforce `redirect: "manual"` so optional `HF_SPACE_TOKEN` (`Authorization: Bearer <token>`) and `BACKEND_PROXY_SECRET` are never forwarded across unintended HTTP redirects, and FastAPI session lookup prioritizes `HttpOnly` session cookies over proxy-forwarded `Authorization` headers while keeping CSRF validation active.
- **Public Demo-Only Initial Default (`PUBLIC_DEMO_ONLY_MODE=true`):** `.env.production.example` enables `PUBLIC_DEMO_ONLY_MODE=true` by default so initial public deployments restrict uploads to the `4` curated SHA-256 synthetic PDFs (`frontend/samples/*.pdf`, bundled into `/api/demo` via `outputFileTracingIncludes` + `prebuild`). `SessionResponse.public_demo_only` informs `DocumentLibrary` to display a clear notice and disable arbitrary user file uploads cleanly.

---

## 4. Step-by-Step Zero-Cost Production Deployment Runbook

1. **Neon PostgreSQL + `pgvector` (Free) — `tutorgpt-prod` (Completed):**
   - Project `fragrant-sunset-32060419` (`production` branch) is migrated via Alembic to `0004_p3_pgvector_embeddings (head)` with `vector 0.8.7`, `chunk_embeddings` (`vector(384)`), and zero-compute recovery branch `recovery-pre-0004`.
2. **Groq Free API Key (Completed):**
   - Project-scoped `GROQ_API_KEY` generated at `https://console.groq.com` (`35/40` capability probe + dev/held-out eval completed and verified).
3. **Deploy FastAPI Container (Render Free Docker Web Service via [`render.yaml`](../render.yaml)):**
   - Connect private GitHub repo `Arulpathi/tutor-gpt-rag` (`main` branch, `runtime: docker`, `plan: free`, `healthCheckPath: /health`). Keep `Arulpathi/tutor-gpt-rag` private.
   - Configure Dashboard secrets (`sync: false`): `DATABASE_URL` (Neon TLS URI), `SESSION_SECRET`, `PROXY_SHARED_SECRET`, `GROQ_API_KEY`, and `ALLOWED_ORIGINS=["https://<vercel-app>.vercel.app"]`. `render.yaml` supplies `PORT=10000`, `VECTOR_STORE_PROVIDER=pgvector`, `READINESS_CHECK_DB=true`, `READINESS_CHECK_QDRANT=false`, `PUBLIC_DEMO_ONLY_MODE=true`, `PARSER_TIMEOUT_SECONDS=60`, `INDEXING_TIMEOUT_SECONDS=120`, `STALE_PROCESSING_TIMEOUT_SECONDS=180`, `PGVECTOR_TIMEOUT_SECONDS=15.0`, `RETRIEVAL_TIMEOUT_SECONDS=15.0`, and `--workers 1`.
   - Verify `https://<render-app>.onrender.com/health` and `/ready` return `200 OK` (`database: "ok"`, `pgvector: "ok"`), and direct `POST /api/v1/sessions` without `X-TutorGPT-Proxy-Secret` returns `403 FORBIDDEN_DIRECT_ACCESS`.
4. **Deploy Next.js Frontend (Vercel Hobby):**
   - Set Root Directory to `frontend/` (uses [`frontend/vercel.json`](../frontend/vercel.json), `prebuild` syncing `frontend/samples/*.pdf`, `outputFileTracingIncludes` bundling all `4` PDFs into `/api/demo`, and Render-aligned `maxDuration` `150s`–`240s`).
   - Configure Server Environment Variables from [`frontend/.env.production.example`](../frontend/.env.production.example): `BACKEND_INTERNAL_URL=https://<render-app>.onrender.com`, `BACKEND_PROXY_SECRET` (matching `PROXY_SHARED_SECRET`), `PROXY_MAX_UPLOAD_BYTES=4456448`, `PROXY_MAX_RESPONSE_BYTES=4194304`, `ALLOW_INSECURE_LOCAL_COOKIES=false` (leave `HF_SPACE_TOKEN` unset on Render). Keep zero credentials in `NEXT_PUBLIC_*`.
- **P4 Personal-Workspace Container Benchmark (`--cpus=0.1 --memory=512m --memory-swap=512m`, `APP_ENV=production`, `VECTOR_STORE_PROVIDER=pgvector`, `PERSONAL_WORKSPACE_ENABLED=true`, `PUBLIC_DEMO_ONLY_MODE=false`, `FakeLLMProvider`, real `FastEmbed`):**
  - Container boot to `/ready` (`database: "ok"`, `pgvector: "ok"`): `40.68s`.
  - PDF #1 (`8` pages, `8` chunks, `6,024 B`): upload `17.97s`, cold FastEmbed index `56.39s`. PDF #2 (`14` pages, `14` chunks, `9,526 B`): upload `17.90s`, warm FastEmbed index `45.89s`.
  - Hybrid search: `1.69s`; 5 sequential grounded chat turns: `1.50s`–`2.50s` (`AI Questions` `5/5`); 6th AI turn blocked cleanly (`429`); 3rd PDF & 21-page PDF rejected (`422`); concurrent personal upload slot (`MAX_CONCURRENT_INGESTIONS=1`) returned `[201, 503 INGESTION_BUSY]`.
  - **Measured Memory Headroom:** `PeakMiB = 481.81 / 512.0 MiB` (`505,217,024` bytes), post-test `CurrentMiB = 461.44 MiB`, `docker stats` steady RSS `344.8 MiB`, `OOMKilled = false`. Note that concurrent heavy workloads sit within `~30 MiB` of the hard `512 MiB` ceiling on Render Free, justifying `MAX_CONCURRENT_INGESTIONS=1`, `MAX_CONCURRENT_INDEXING=1`, conservative personal ceilings (`2` docs / `2 MiB` / `20` pages / `40` chunks), and PostgreSQL `global_budget_windows` gating (`30` ingestions/hr, `20` personal sessions/hr).

---

## 5. Exact Production Steps Required to Enable P4 (`Study My Documents`) After PR Approval

Do **not** apply these to production until the P4 PR is reviewed and approved:

1. **Apply Additive PostgreSQL Migration on Neon `tutorgpt-prod`:** Run `alembic upgrade head` against a recovery branch checkpoint to apply `0005_p4_workspace_modes` (`sessions.mode` defaulting existing rows to `'demo'`, `sessions.ai_questions_used` defaulting to `0`, and `global_budget_windows`).
2. **Toggle Render Backend Environment Variables (Dashboard / [`render.yaml`](../render.yaml)):**
   - Set `PUBLIC_DEMO_ONLY_MODE=false`
   - Set `PERSONAL_WORKSPACE_ENABLED=true`
   - Keep `MAX_CONCURRENT_INGESTIONS=1`, `MAX_CONCURRENT_INDEXING=1`, and conservative P4 limits (`PERSONAL_MAX_DOCUMENTS_PER_SESSION=2`, `PERSONAL_MAX_UPLOAD_BYTES=2097152`, `PERSONAL_MAX_SESSION_STORAGE_BYTES=4194304`, `PERSONAL_MAX_PDF_PAGES=20`, `PERSONAL_MAX_CHUNKS_PER_DOC=40`, `PERSONAL_SESSION_TTL_SECONDS=7200`, `PERSONAL_CHAT_TURN_LIMIT=5`, `GLOBAL_BUDGET_WINDOW_SECONDS=3600`, `GLOBAL_MAX_PERSONAL_SESSIONS_PER_WINDOW=20`, `GLOBAL_MAX_INGESTIONS_PER_WINDOW=30`).
3. **Frontend (Vercel Hobby):** No new Vercel env vars are required; redeploy from `main` so `/api/v1/sessions/capabilities`, the dual landing cards (`Explore Demo` vs. `Study My Documents`), and personal upload controls are live under the existing `4.5 MB` Vercel proxy ceiling (`PROXY_MAX_UPLOAD_BYTES=4456448`).

**Rollout review note:** The original P4 benchmark measures small synthetic PDFs, not every possible 2 MiB PDF. The constrained 1/1 profile now shares a processing slot across upload/parsing, indexing, retrieval, and grounded chat; indexing attempts also have their own persistent budget, using the ingestion limit. Re-test under the constrained container before broad anonymous enablement. Apply the additive migration before deploying the P4 backend; verify schema and readiness before switching traffic or enabling personal workspaces. The recovery branch is a checkpoint, not the migration target; migrate the production branch only after a verified checkpoint exists. Personal data expires logically after its TTL; cleanup can run only when the service is awake.
