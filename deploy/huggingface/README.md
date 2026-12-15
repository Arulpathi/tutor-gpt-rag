---
title: TutorGPT API Backend
emoji: 📚
colorFrom: indigo
colorTo: slate
sdk: docker
app_port: 7860
python_version: "3.12"
pinned: false
---

# TutorGPT FastAPI Backend Space Metadata Template

Copy this YAML frontmatter into the top of `README.md` ONLY inside a dedicated Hugging Face Docker Space repository (do NOT push private secrets here; configure `SESSION_SECRET`, `PROXY_SHARED_SECRET`, `DATABASE_URL`, `QDRANT_URL`, `QDRANT_API_KEY`, and `GROQ_API_KEY` exclusively under Space **Settings > Variables and secrets**).

Required Space Variables:
- `APP_ENV=production`
- `PORT=7860`
- `SESSION_COOKIE_SECURE=true`
- `REQUIRE_PROXY_SHARED_SECRET=true`
- `PUBLIC_DEMO_ONLY_MODE=true`
- `READINESS_CHECK_DB=true`
- `READINESS_CHECK_QDRANT=true`
- `MAX_UPLOAD_BYTES=4194304`
- `ALLOWED_ORIGINS=["https://your-tutorgpt-app.vercel.app"]`
