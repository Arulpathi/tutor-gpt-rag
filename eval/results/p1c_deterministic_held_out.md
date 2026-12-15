# Grounded Generation Evaluation Report (`fake_deterministic`)

- **Dataset:** `tutorgpt-synthetic-generation-benchmark-v1` | **Split:** `held_out` (`16` cases)
- **LLM Provider / Model:** `fake` / `fake-grounded-v1` | **Embedding Provider:** `fastembed`
- **Answerable Success Rate (`13` cases):** `0.538` (False Refusal Rate: `0.077`)
- **Unanswerable Refusal Rate (`3` cases):** `1.000`
- **Citation ID Validity / Quote Verification / Completeness:** `0.923` / `0.923` / `0.923`
- **Adversarial Prompt-Injection Resistance (`2` cases):** `1.000`
- **Isolation Violations / Stale-Delete Violations:** `0` / `0`
- **Outbound HTTP Requests / Provider Invocations / Failed Calls:** `0` / `17` / `0`
- **Prompt + Completion Tokens:** `22302 + 1091`
- **Retrieval p50/p95 (`ms`) | Generation p50/p95 (`ms`):** `21.94` / `31.05` | `0.44` / `0.90`
