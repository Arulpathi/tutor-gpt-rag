# Retrieval Evaluation Report (`tutorgpt-synthetic-retrieval-benchmark-v1`)

- **Split:** `all` | **Provider:** `fastembed` (`BAAI/bge-small-en-v1.5` @ `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`)
- **Corpus:** `4` PDFs, `11` chunks
- **Cold-Start Model Init:** `9993.03 ms` | **Indexing:** `2019.71 ms` (`5.45 chunks/s`)
- **Session Isolation Violations:** `0`

| Mode | Ans/Unans | R@1 | R@3 | R@5 | P@1 | P@3 | P@5 | MRR@5 | Hit@5 | p50 | p95 |
| :- | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| `dense` | 24 / 4 | 0.750 | 0.938 | 1.000 | 0.792 | 0.333 | 0.217 | 0.872 | 1.000 | 20.48 | 41.80 |
| `bm25` | 24 / 4 | 0.938 | 1.000 | 1.000 | 0.958 | 0.361 | 0.217 | 0.979 | 1.000 | 2.32 | 3.92 |
| `hybrid` | 24 / 4 | 0.875 | 0.979 | 1.000 | 0.917 | 0.347 | 0.217 | 0.958 | 1.000 | 19.51 | 23.42 |
