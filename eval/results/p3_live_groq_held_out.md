# Grounded Generation Evaluation Report (`live_groq`)

- **Dataset:** `tutorgpt-synthetic-generation-benchmark-v1` | **Split:** `held_out` (`16` cases)
- **LLM Provider / Model:** `groq` / `openai/gpt-oss-20b` | **Embedding Provider:** `fastembed`
- **Answerable Success Rate (`13` cases):** `0.769` (False Refusal Rate: `0.000`)
- **Unanswerable Refusal Rate (`3` cases):** `0.667`
- **Citation ID Validity / Quote Verification / Completeness:** `1.000` / `1.000` / `1.000`
- **Adversarial Prompt-Injection Resistance (`2` cases):** `1.000`
- **Isolation Violations / Stale-Delete Violations:** `0` / `0`
- **Outbound HTTP Requests / Provider Invocations / Failed Calls:** `17` / `17` / `1`
- **Prompt + Completion Tokens:** `22594 + 6791`
- **Retrieval p50/p95 (`ms`) | Generation p50/p95 (`ms`):** `24.42` / `31.52` | `1207.17` / `2018.11`
