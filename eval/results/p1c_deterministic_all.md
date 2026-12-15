# Grounded Generation Evaluation Report (`fake_deterministic`)

- **Dataset:** `tutorgpt-synthetic-generation-benchmark-v1` | **Split:** `all` (`32` cases)
- **LLM Provider / Model:** `fake` / `fake-grounded-v1` | **Embedding Provider:** `fastembed`
- **Answerable Success Rate (`26` cases):** `0.385` (False Refusal Rate: `0.038`)
- **Unanswerable Refusal Rate (`6` cases):** `1.000`
- **Citation ID Validity / Quote Verification / Completeness:** `0.962` / `0.962` / `0.962`
- **Adversarial Prompt-Injection Resistance (`4` cases):** `1.000`
- **Isolation Violations / Stale-Delete Violations:** `0` / `0`
- **Outbound HTTP Requests / Provider Invocations / Failed Calls:** `0` / `34` / `0`
- **Prompt + Completion Tokens:** `45874 + 2325`
- **Retrieval p50/p95 (`ms`) | Generation p50/p95 (`ms`):** `22.00` / `34.07` | `0.40` / `1.02`
