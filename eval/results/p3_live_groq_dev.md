# Grounded Generation Evaluation Report (`live_groq`)

- **Dataset:** `tutorgpt-synthetic-generation-benchmark-v1` | **Split:** `dev` (`16` cases)
- **LLM Provider / Model:** `groq` / `openai/gpt-oss-20b` | **Embedding Provider:** `fastembed`
- **Answerable Success Rate (`13` cases):** `0.615` (False Refusal Rate: `0.077`)
- **Unanswerable Refusal Rate (`3` cases):** `1.000`
- **Citation ID Validity / Quote Verification / Completeness:** `0.846` / `0.846` / `0.846`
- **Adversarial Prompt-Injection Resistance (`2` cases):** `1.000`
- **Isolation Violations / Stale-Delete Violations:** `1` / `0`
- **Outbound HTTP Requests / Provider Invocations / Failed Calls:** `17` / `17` / `1`
- **Prompt + Completion Tokens:** `23253 + 4970`
- **Retrieval p50/p95 (`ms`) | Generation p50/p95 (`ms`):** `23.28` / `32.66` | `883.14` / `3166.46`
