# Grounded Generation Evaluation Report (`fake_deterministic`)

- **Dataset:** `tutorgpt-synthetic-generation-benchmark-v1` | **Split:** `dev` (`16` cases)
- **LLM Provider / Model:** `fake` / `fake-grounded-v1` | **Embedding Provider:** `fastembed`
- **Answerable Success Rate (`13` cases):** `0.231` (False Refusal Rate: `0.000`)
- **Unanswerable Refusal Rate (`3` cases):** `1.000`
- **Citation ID Validity / Quote Verification / Completeness:** `1.000` / `1.000` / `1.000`
- **Adversarial Prompt-Injection Resistance (`2` cases):** `1.000`
- **Isolation Violations / Stale-Delete Violations:** `0` / `0`
- **Outbound HTTP Requests / Provider Invocations / Failed Calls:** `0` / `17` / `0`
- **Prompt + Completion Tokens:** `23572 + 1234`
- **Retrieval p50/p95 (`ms`) | Generation p50/p95 (`ms`):** `20.99` / `42.35` | `0.43` / `0.88`
