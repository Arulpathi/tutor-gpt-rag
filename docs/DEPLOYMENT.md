# Deployment & Free-First Feasibility Analysis — TutorGPT (`tutor-gpt-rag`)

> **Status:** P2 builds and verifies the complete 4-service Docker Compose stack locally (`frontend` + `backend` + `postgres` + `qdrant`). **No cloud deployment or paid billing has been enabled yet**; this document evaluates verified free-tier platform constraints for P3.

---

## 1. Resource Profile & Architectural Constraints

| Component | Measured / Expected Footprint | Persistence & Runtime Sensitivity |
| :--- | :--- | :--- |
| **Next.js 15 (`frontend/`)** | Lightweight Node 22 standalone SSR/proxy (`~80–150 MB` RAM) | Stateless; holds `BACKEND_INTERNAL_URL`, bundles `data/samples/` for `/api/demo`, forwards first-party cookies & CSRF tokens without storing credentials in `localStorage`. |
| **FastAPI (`backend/`)** | Python 3.12 + `FastEmbed` ONNX (`BAAI/bge-small-en-v1.5`: `~67 MB` quantized weights / `191.52 MB` HF cache; **`313.0 MB` peak container RSS measured during retrieval benchmark**) + isolated `pypdf` child process | Needs `>= 1 GB` RAM headroom for comfortable concurrent parsing & ONNX inference; ephemeral container FS loses downloaded HF cache on cold restart unless baked into image or cached. |
| **PostgreSQL 16** | Authoritative metadata (`sessions`, `documents`, `document_chunks`, `conversations`, `vector_cleanup_outbox`) | Must be persistent & always reachable over TLS (`DATABASE_URL` via `psycopg`). |
| **Qdrant v1.13+** | 384-dim cosine vector store (IDs + filtering metadata only, zero raw text) | Persistent external cluster or local volume; temporary unavailability triggers safe `503` / outbox retries. |
| **Groq API (`openai/gpt-oss-20b`)** | External HTTPS inference (`GROQ_API_KEY` server-only) | Subject to free-tier RPM/TPM limits; protected by explicit user consent + `LLM_SERVER_OUTBOUND_LIMIT` + `retrieval_only_fallback`. |

---

## 2. Verified Free-Tier Platform Limits

All figures below were checked against official platform documentation during P2 planning:

1. **Vercel Hobby Plan (`frontend/`):**
   - **Cost & Eligibility:** `$0/month` — **strictly for personal, non-commercial portfolio/learning use**.
   - **Limits:** `100 GB` fast data transfer/month, `1,000,000` edge requests/month, `1,000,000` serverless function invocations/month, `4 hours` active CPU/month, `360 GB-hours` provisioned memory/month, `2` daily cron jobs max.
   - **Same-Origin Suitability:** Next.js Route Handlers (`/api/v1/[...path]`, `/api/demo`) run server-side on Vercel and forward `HttpOnly`, `SameSite=Lax`, `Secure` cookies over a single first-party origin (`https://<app>.vercel.app`), avoiding cross-origin cookie blocking (`__Host-`/third-party cookie restrictions) and wildcard CORS.

2. **Render Free Web Service (`backend/` candidate):**
   - **Limits:** `$0/month`, **`512 MB` RAM**, **`0.1` CPU**, `750` free instance hours/month, ephemeral filesystem.
   - **Sleep & Cold Start:** Spins down after **`15 minutes` of inactivity**; next request triggers **`~60s` cold start**. Restarts wipe temporary `/tmp` and unpersisted HF caches.
   - **Critical Risk:** Because `FastEmbed` ONNX measured **`313.0 MB` peak container RSS** alone, adding Uvicorn + SQLAlchemy + a `pypdf` subprocess inside **`512 MB` RAM** gives minimal headroom and risks OOM kills under concurrent requests unless strictly serialized (`--workers 1`, `MAX_CONCURRENT_INGESTIONS=1`, `MAX_CONCURRENT_INDEXING=1`).

3. **Hugging Face Spaces (`cpu-basic` `backend/` candidate):**
   - **Limits:** `$0/hr` hardware (`2` vCPUs, **`16 GB` RAM**, `50 GB` non-persistent disk), auto-sleeps after inactivity.
   - **Account Eligibility Caveat:** Docker/compute-backed Spaces can carry account plan eligibility requirements depending on current HF policies (whereas Static HTML Spaces have none). Verify Docker Space creation eligibility cleanly before selecting. When eligible, `16 GB` RAM completely eliminates the `512 MB` FastEmbed OOM bottleneck.

4. **Neon PostgreSQL Free Plan (`postgres`):**
   - **Limits:** `$0/month`, **`1 GB` storage per project** (`20 GB` account cap), **`100` CU-hours/month** (scales up to `2` CU when active), `5 GB` public egress/month, auto-scales to zero after **`5 minutes` inactivity** (`<1s` wake latency).
   - **Suitability:** Well suited for TutorGPT metadata; cold wake-up adds minor latency on the first query after idle periods (`DB_CONNECT_TIMEOUT_SECONDS=5` recommended if waking from scale-to-zero).

5. **Qdrant Cloud Free Cluster (`qdrant`):**
   - **Limits:** `$0/month`, **`1 GB` RAM**, `0.5` vCPU, **`4 GB` disk** (~1M vectors), single node, zero uptime SLA.
   - **Inactivity Rule:** Free clusters are **automatically suspended after `1 week` of inactivity and permanently deleted after `4 weeks`** if not reactivated. Collections must be re-initialized (`ensure_collection_ready`) or re-seeded if suspended/deleted after extended idle periods.

---

## 3. Session Security, HTTPS & Proxy Routing in Production

1. **Same-Origin Routing:** Browser requests hit `https://<frontend-host>/api/v1/*` and `/api/demo`. The Next.js Route Handler forwards exclusively allowlisted routes (`isAllowedApiPath`) to `BACKEND_INTERNAL_URL` with zero client-controlled URL parameters (preventing SSRF).
2. **Cookies & CSRF:**
   - Set `SESSION_COOKIE_SECURE=true` in production (`app_env=production` enforces this invariant automatically in `Settings`).
   - Next.js proxy preserves `HttpOnly` and `SameSite=Lax` flags when downstream traffic is HTTPS (`X-Forwarded-Proto: https`) and strips `Secure` **only** when running plain HTTP on `127.0.0.1` locally.
   - Do **not** switch to `localStorage` tokens or wildcard `ALLOWED_ORIGINS=["*"]`.
   - Set `ALLOWED_ORIGINS=["https://<frontend-host>"]` on FastAPI so backend origin verification matches the browser origin forwarded by the proxy.

---

## 4. Recommended P3 Deployment Architecture (Free-First)

- **Recommended Layout (if `>= 1 GB` RAM Docker backend host is available cleanly at `$0`):**
  1. **Frontend:** Vercel Hobby (`Next.js 15`, same-origin `/api/v1/*` + `/api/demo` proxy).
  2. **Backend API:** Docker container host with `>= 1–2 GB` RAM (e.g., eligible Hugging Face Space Docker runtime, or approved host), single worker (`--workers 1`), `BAAI/bge-small-en-v1.5` ONNX cache warmed on startup/image build, `GROQ_API_KEY` stored exclusively in backend secrets.
  3. **Metadata DB:** Neon Free PostgreSQL (`1 GB`, `alembic upgrade head` run pre-boot, `DB_CONNECT_TIMEOUT_SECONDS=5`).
  4. **Vector DB:** Qdrant Cloud Free (`1 GB` cluster, API key over HTTPS).
- **Constrained Fallback (if using Render Free `512 MB`):**
  - Pre-download ONNX model in image OR test peak RSS under `--workers 1`, `MAX_CONCURRENT_INGESTIONS=1`, `MAX_CONCURRENT_INDEXING=1`, `EMBEDDING_BATCH_SIZE=8`. Do not promise zero-OOM availability on `512 MB` until measured cleanly under load.
- **No Unmeasured Guarantees:** Sleeping instances (Render `15 min`, Neon `5 min`, Qdrant `1 week` suspend / `4 week` delete) mean P3 must include a `/ready` warmup note and synthetic-demo re-seed resilience without claiming 24/7 HA SLA.
