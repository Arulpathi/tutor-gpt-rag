"""Reproducible CLI retrieval evaluation runner comparing dense, BM25, and hybrid RRF."""

import argparse
import asyncio
import json
import os
import platform
import tempfile
import time
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi.testclient import TestClient

from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.rag.retrieval_service import execute_retrieval_search
from backend.app.storage.database import Base
from eval.metrics import hit_rate_at_k, mrr_at_k, percentile, precision_at_k, recall_at_k


def _match_relevant_chunks(
    indexed_chunks: list[dict[str, Any]],
    relevant_spans: list[dict[str, Any]],
) -> set[str]:
    matched: set[str] = set()
    for chunk in indexed_chunks:
        text_lower = " ".join(str(chunk["text"]).lower().split())
        for span in relevant_spans:
            if (
                chunk["filename"] == span["filename"]
                and int(chunk["page_number"]) == int(span["page_number"])
                and all(
                    " ".join(str(sub).lower().split()) in text_lower for sub in span["must_contain"]
                )
            ):
                matched.add(str(chunk["chunk_id"]))
    return matched


def _evaluate_mode(
    *,
    mode: str,
    queries: list[dict[str, Any]],
    relevant_by_query_id: dict[str, set[str]],
    app: Any,
    session_id: UUID,
    doc_ids: list[UUID],
    settings: Settings,
) -> dict[str, Any]:
    latencies_ms: list[float] = []
    recalls_1: list[float] = []
    recalls_3: list[float] = []
    recalls_5: list[float] = []
    precisions_1: list[float] = []
    precisions_3: list[float] = []
    precisions_5: list[float] = []
    mrrs_5: list[float] = []
    hits_5: list[float] = []
    unanswerable_top1_scores: list[float] = []
    per_query: list[dict[str, Any]] = []

    for q in queries:
        qid = str(q["id"])
        response = execute_retrieval_search(
            app.state.db_session_factory,
            session_id=session_id,
            query=str(q["query"]),
            requested_document_ids=doc_ids,
            retrieval_mode=mode,
            top_k=5,
            settings=settings,
            embedding_provider=app.state.embedding_provider,
            vector_store=app.state.vector_store,
            bm25_cache=app.state.bm25_cache,
        )
        latencies_ms.append(response.retrieval_latency_ms)
        retrieved_ids = [str(item.chunk_id) for item in response.results]

        if q["answerable"]:
            rel_ids = relevant_by_query_id[qid]
            r1 = recall_at_k(retrieved_ids, rel_ids, 1)
            r3 = recall_at_k(retrieved_ids, rel_ids, 3)
            r5 = recall_at_k(retrieved_ids, rel_ids, 5)
            p1 = precision_at_k(retrieved_ids, rel_ids, 1)
            p3 = precision_at_k(retrieved_ids, rel_ids, 3)
            p5 = precision_at_k(retrieved_ids, rel_ids, 5)
            mrr5 = mrr_at_k(retrieved_ids, rel_ids, 5)
            hr5 = hit_rate_at_k(retrieved_ids, rel_ids, 5)

            recalls_1.append(r1)
            recalls_3.append(r3)
            recalls_5.append(r5)
            precisions_1.append(p1)
            precisions_3.append(p3)
            precisions_5.append(p5)
            mrrs_5.append(mrr5)
            hits_5.append(hr5)

            per_query.append(
                {
                    "id": qid,
                    "split": q["split"],
                    "category": q["category"],
                    "answerable": True,
                    "relevant_count": len(rel_ids),
                    "recall_at_5": round(r5, 4),
                    "mrr_at_5": round(mrr5, 4),
                    "latency_ms": response.retrieval_latency_ms,
                }
            )
        else:
            top1_score = 0.0
            if response.results:
                first = response.results[0]
                top1_score = float(
                    first.dense_score
                    if mode == "dense" and first.dense_score is not None
                    else first.bm25_score
                    if mode == "bm25" and first.bm25_score is not None
                    else first.rrf_score or 0.0
                )
            unanswerable_top1_scores.append(top1_score)
            per_query.append(
                {
                    "id": qid,
                    "split": q["split"],
                    "category": q["category"],
                    "answerable": False,
                    "top1_score": round(top1_score, 4),
                    "latency_ms": response.retrieval_latency_ms,
                }
            )

    n_ans = len(recalls_5)
    n_unans = len(unanswerable_top1_scores)
    return {
        "mode": mode,
        "evaluated_total": len(queries),
        "answerable_count": n_ans,
        "unanswerable_count": n_unans,
        "recall_at_1": round(sum(recalls_1) / n_ans, 4) if n_ans else 0.0,
        "recall_at_3": round(sum(recalls_3) / n_ans, 4) if n_ans else 0.0,
        "recall_at_5": round(sum(recalls_5) / n_ans, 4) if n_ans else 0.0,
        "precision_at_1": round(sum(precisions_1) / n_ans, 4) if n_ans else 0.0,
        "precision_at_3": round(sum(precisions_3) / n_ans, 4) if n_ans else 0.0,
        "precision_at_5": round(sum(precisions_5) / n_ans, 4) if n_ans else 0.0,
        "mrr_at_5": round(sum(mrrs_5) / n_ans, 4) if n_ans else 0.0,
        "hit_rate_at_5": round(sum(hits_5) / n_ans, 4) if n_ans else 0.0,
        "latency_p50_ms": round(percentile(latencies_ms, 50), 2),
        "latency_p95_ms": round(percentile(latencies_ms, 95), 2),
        "unanswerable_top1_mean_score": (
            round(sum(unanswerable_top1_scores) / n_unans, 4) if n_unans else 0.0
        ),
        "per_query": per_query,
    }


def run_benchmark(
    *,
    dataset_path: Path,
    corpus_dir: Path,
    provider: str = "fake",
    split: str = "all",
    qdrant_mode: str = "memory",
    qdrant_url: str = "http://localhost:6333",
    vector_store_provider: str = "qdrant",
    database_url: str | None = None,
) -> dict[str, Any]:
    """Execute reproducible retrieval evaluation across dense, bm25, and hybrid."""
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    all_queries: list[dict[str, Any]] = dataset["queries"]
    if split != "all":
        queries = [q for q in all_queries if q["split"] == split]
    else:
        queries = all_queries

    with tempfile.TemporaryDirectory(prefix="tutorgpt_eval_") as tmp_dir_raw:
        tmp_dir = Path(tmp_dir_raw)
        db_path = tmp_dir / "eval.db"
        resolved_db_url = database_url or f"sqlite:///{db_path.as_posix()}"
        settings = Settings(
            app_env="test",
            database_url=resolved_db_url,
            temp_upload_dir=str(tmp_dir / "uploads"),
            embedding_provider=provider,  # type: ignore[arg-type]
            vector_store_provider=vector_store_provider,  # type: ignore[arg-type]
            qdrant_mode=qdrant_mode,  # type: ignore[arg-type]
            qdrant_url=qdrant_url,
            qdrant_collection=f"tutorgpt_eval_{os.getpid()}",
            upload_rate_limit=100,
            session_create_rate_limit=100,
        )
        app = create_app(settings)
        if vector_store_provider == "pgvector" and database_url:
            from alembic import command as alembic_command
            from alembic.config import Config as AlembicConfig

            cfg = AlembicConfig(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
            cfg.set_main_option("sqlalchemy.url", settings.database_url)
            alembic_command.upgrade(cfg, "head")
        else:
            Base.metadata.create_all(bind=app.state.db_engine)

        with TestClient(app) as client:
            sess_a = client.post("/api/v1/sessions", json={"mode": "demo"}).json()
            session_a_id = UUID(sess_a["session_id"])
            csrf_a = sess_a["csrf_token"]

            # Cold-start model initialization timing separated from warm retrieval.
            cold_start = time.perf_counter()
            app.state.embedding_provider.embed_query("warmup retrieval query")
            cold_start_ms = round((time.perf_counter() - cold_start) * 1000.0, 2)

            doc_ids: list[UUID] = []
            indexed_chunks: list[dict[str, Any]] = []
            total_indexing_sec = 0.0

            for fname in dataset["corpus_files"]:
                pdf_path = corpus_dir / fname
                up = client.post(
                    "/api/v1/documents",
                    files={"file": (fname, pdf_path.read_bytes(), "application/pdf")},
                    headers={"X-CSRF-Token": csrf_a},
                )
                if up.status_code != 201:
                    raise RuntimeError(f"Failed to upload corpus file {fname}: {up.text}")
                doc_id = UUID(up.json()["id"])

                idx_start = time.perf_counter()
                idx_resp = client.post(
                    f"/api/v1/documents/{doc_id}/index",
                    headers={"X-CSRF-Token": csrf_a},
                )
                total_indexing_sec += time.perf_counter() - idx_start
                if idx_resp.status_code != 200:
                    raise RuntimeError(f"Failed to index {fname}: {idx_resp.text}")
                doc_ids.append(doc_id)

                chunk_rows = client.get(f"/api/v1/documents/{doc_id}/chunks?limit=200").json()[
                    "items"
                ]
                for row in chunk_rows:
                    indexed_chunks.append(
                        {
                            "chunk_id": row["id"],
                            "filename": fname,
                            "page_number": row["page_number"],
                            "text": row["text"],
                        }
                    )

            relevant_by_query_id: dict[str, set[str]] = {}
            for q in queries:
                if q["answerable"]:
                    rel = _match_relevant_chunks(indexed_chunks, q["relevant_spans"])
                    if not rel:
                        raise ValueError(
                            f"Answerable query {q['id']} matched 0 chunks in synthetic corpus"
                        )
                    relevant_by_query_id[str(q["id"])] = rel

            mode_results: dict[str, Any] = {}
            for mode in ("dense", "bm25", "hybrid"):
                mode_results[mode] = _evaluate_mode(
                    mode=mode,
                    queries=queries,
                    relevant_by_query_id=relevant_by_query_id,
                    app=app,
                    session_id=session_a_id,
                    doc_ids=doc_ids,
                    settings=settings,
                )

            # Session isolation probe: separate session must never see Session A's documents.
            isolation_violations = 0
            client_b = TestClient(app)
            sess_b = client_b.post("/api/v1/sessions", json={"mode": "demo"}).json()
            csrf_b = sess_b["csrf_token"]
            for doc_id in doc_ids:
                if client_b.get(f"/api/v1/documents/{doc_id}").status_code != 404:
                    isolation_violations += 1
            probe_search = client_b.post(
                "/api/v1/retrieval/search",
                json={"query": "CS204-FICT", "document_ids": [str(doc_ids[0])], "top_k": 5},
                headers={"X-CSRF-Token": csrf_b},
            )
            if probe_search.status_code != 404:
                isolation_violations += 1

            # Cleanup Qdrant test collection or Postgres eval sessions
            if vector_store_provider == "qdrant" and qdrant_mode == "remote":
                try:
                    app.state.vector_store._get_client().delete_collection(
                        settings.qdrant_collection
                    )
                except Exception:
                    pass
            client.delete("/api/v1/sessions/current", headers={"X-CSRF-Token": csrf_a})
            client_b.delete("/api/v1/sessions/current", headers={"X-CSRF-Token": csrf_b})

        indexing_ms = round(total_indexing_sec * 1000.0, 2)
        throughput = (
            round(len(indexed_chunks) / total_indexing_sec, 2) if total_indexing_sec else 0.0
        )

        return {
            "dataset": dataset["dataset_name"],
            "split": split,
            "corpus_documents": len(doc_ids),
            "indexed_chunks": len(indexed_chunks),
            "provider": provider,
            "embedding_model": settings.embedding_model,
            "embedding_revision": (
                settings.embedding_model_revision if provider == "fastembed" else "fake-v1"
            ),
            "retrieval_config": {
                "candidate_k": settings.retrieval_candidate_k,
                "rrf_k": settings.retrieval_rrf_k,
                "top_k": settings.retrieval_default_top_k,
                "query_prefix": settings.embedding_query_prefix,
            },
            "runtime_context": {
                "platform": platform.platform(),
                "python_version": platform.python_version(),
                "cpu_count": os.cpu_count(),
                "vector_store_provider": vector_store_provider,
                "qdrant_mode": qdrant_mode if vector_store_provider == "qdrant" else None,
            },
            "cold_start_model_init_ms": cold_start_ms,
            "indexing_total_ms": indexing_ms,
            "indexing_throughput_chunks_per_sec": throughput,
            "isolation_violations": isolation_violations,
            "modes": mode_results,
        }


def format_markdown_summary(report: dict[str, Any]) -> str:
    """Format benchmark report as a clean human-readable Markdown summary."""
    lines = [
        f"# Retrieval Evaluation Report (`{report['dataset']}`)",
        "",
        f"- **Split:** `{report['split']}` | **Provider:** `{report['provider']}` "
        f"(`{report['embedding_model']}` @ `{report['embedding_revision']}`)",
        f"- **Corpus:** `{report['corpus_documents']}` PDFs, `{report['indexed_chunks']}` chunks",
        f"- **Cold-Start Model Init:** `{report['cold_start_model_init_ms']} ms` | "
        f"**Indexing:** `{report['indexing_total_ms']} ms` "
        f"(`{report['indexing_throughput_chunks_per_sec']} chunks/s`)",
        f"- **Session Isolation Violations:** `{report['isolation_violations']}`",
        "",
        "| Mode | Ans/Unans | R@1 | R@3 | R@5 | P@1 | P@3 | P@5 | MRR@5 | Hit@5 | p50 | p95 |",
        "| :- | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: |",
    ]
    for mode in ("dense", "bm25", "hybrid"):
        m = report["modes"][mode]
        lines.append(
            f"| `{mode}` | {m['answerable_count']} / {m['unanswerable_count']} | "
            f"{m['recall_at_1']:.3f} | {m['recall_at_3']:.3f} | {m['recall_at_5']:.3f} | "
            f"{m['precision_at_1']:.3f} | {m['precision_at_3']:.3f} | {m['precision_at_5']:.3f} | "
            f"{m['mrr_at_5']:.3f} | {m['hit_rate_at_5']:.3f} | "
            f"{m['latency_p50_ms']:.2f} | {m['latency_p95_ms']:.2f} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run TutorGPT retrieval benchmark.")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path("eval/benchmark_dataset.json"),
    )
    parser.add_argument(
        "--corpus-dir",
        type=Path,
        default=Path("data/samples"),
    )
    parser.add_argument("--provider", choices=["fastembed", "fake"], default="fastembed")
    parser.add_argument("--split", choices=["all", "dev", "held_out"], default="all")
    parser.add_argument("--vector-store", choices=["qdrant", "pgvector"], default="qdrant")
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--qdrant-mode", choices=["memory", "remote"], default="memory")
    parser.add_argument("--qdrant-url", default="http://localhost:6333")
    parser.add_argument("--output-json", type=Path, default=None)
    parser.add_argument("--output-md", type=Path, default=None)
    args = parser.parse_args()

    # Ensure asyncio loop compatibility when called from CLI
    _ = asyncio.get_event_loop_policy()
    report = run_benchmark(
        dataset_path=args.dataset,
        corpus_dir=args.corpus_dir,
        provider=args.provider,
        split=args.split,
        qdrant_mode=args.qdrant_mode,
        qdrant_url=args.qdrant_url,
        vector_store_provider=args.vector_store,
        database_url=args.database_url,
    )
    md = format_markdown_summary(report)
    print(md)

    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if args.output_md:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(md, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
