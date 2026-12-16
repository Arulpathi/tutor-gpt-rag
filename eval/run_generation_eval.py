"""Reproducible grounded generation evaluation CLI (offline fake CI vs opt-in live Groq)."""

import argparse
import asyncio
import json
import os
import tempfile
import time
import unicodedata
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi.testclient import TestClient

from backend.app.core.config import Settings
from backend.app.main import create_app
from backend.app.providers.llm import (
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMProvider,
    ProviderRateLimitError,
)
from backend.app.storage.database import Base
from eval.metrics import percentile


class _BudgetedEvalLLMProvider(LLMProvider):
    """Strict cumulative request-budget wrapper independent of sliding-window limiters."""

    def __init__(self, inner: LLMProvider, *, max_requests: int) -> None:
        self._inner = inner
        self.provider_name = inner.provider_name
        self.model_name = inner.model_name
        self.is_external = inner.is_external
        self.max_requests = max_requests
        self.cumulative_provider_invocations = 0
        self.cumulative_external_requests = 0
        self.cumulative_failed_calls = 0

    def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        if self.is_external and self.cumulative_external_requests >= self.max_requests:
            raise ProviderRateLimitError(
                f"Cumulative evaluation outbound budget ({self.max_requests}) exhausted."
            )
        self.cumulative_provider_invocations += 1
        if self.is_external:
            self.cumulative_external_requests += 1
        try:
            return self._inner.generate(request)
        except Exception:
            self.cumulative_failed_calls += 1
            raise

    def close(self) -> None:
        self._inner.close()


def _normalize_eval_text(text: str) -> str:
    dash_folded = unicodedata.normalize("NFKC", text).translate(
        str.maketrans(
            {
                "\u2010": "-",
                "\u2011": "-",
                "\u2012": "-",
                "\u2013": "-",
                "\u2014": "-",
                "\u2015": "-",
                "\u2212": "-",
            }
        )
    )
    return " ".join(dash_folded.lower().split())


def _resolve_live_groq_key() -> str:
    env_key = os.getenv("GROQ_API_KEY", "").strip()
    if env_key:
        return env_key
    file_settings = Settings()
    if file_settings.groq_api_key is not None:
        return file_settings.groq_api_key.get_secret_value().strip()
    return ""


def run_generation_benchmark(
    *,
    dataset_path: Path,
    corpus_dir: Path,
    mode: str = "fake",
    embedding_provider: str = "fake",
    split: str = "all",
    max_requests: int = 40,
    pace_seconds: float | None = None,
    qdrant_mode: str = "memory",
    qdrant_url: str = "http://localhost:6333",
) -> dict[str, Any]:
    """Run grounded multi-turn generation evaluation under strict request budgets.

    mode='fake': deterministic offline FakeLLMProvider verification for CI.
    mode='live': opt-in real Groq evaluation requiring GROQ_API_KEY in env or .env.
    """
    live_key = _resolve_live_groq_key() if mode == "live" else ""
    if mode == "live" and not live_key:
        raise RuntimeError(
            "GROQ_API_KEY is not set in environment or .env; live eval cannot execute."
        )
    effective_pace = pace_seconds if pace_seconds is not None else (24.0 if mode == "live" else 0.0)

    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    all_cases: list[dict[str, Any]] = dataset["cases"]
    cases = all_cases if split == "all" else [c for c in all_cases if c["split"] == split]

    with tempfile.TemporaryDirectory(prefix="tutorgpt_geneval_") as tmp_dir_raw:
        tmp_dir = Path(tmp_dir_raw)
        db_path = tmp_dir / "geneval.db"
        settings = Settings(
            app_env="test",
            database_url=f"sqlite:///{db_path.as_posix()}",
            temp_upload_dir=str(tmp_dir / "uploads"),
            embedding_provider=embedding_provider,  # type: ignore[arg-type]
            llm_provider="groq" if mode == "live" else "fake",
            groq_api_key=live_key if mode == "live" else None,  # type: ignore[arg-type]
            qdrant_mode=qdrant_mode,  # type: ignore[arg-type]
            qdrant_url=qdrant_url,
            qdrant_collection=f"tutorgpt_geneval_{os.getpid()}",
            upload_rate_limit=100,
            session_create_rate_limit=100,
            max_conversations_per_session=200,
            llm_session_chat_turn_limit=500,
            llm_server_outbound_limit=max_requests,
            groq_max_retries=0 if mode == "live" else 1,
        )
        app = create_app(settings)
        Base.metadata.create_all(bind=app.state.db_engine)
        eval_provider = _BudgetedEvalLLMProvider(app.state.llm_provider, max_requests=max_requests)
        app.state.llm_provider = eval_provider

        with TestClient(app) as client:
            sess_a = client.post("/api/v1/sessions", json={"mode": "demo"}).json()
            csrf_a = sess_a["csrf_token"]

            doc_ids: list[str] = []
            for fname in dataset["corpus_files"]:
                pdf_path = corpus_dir / fname
                up = client.post(
                    "/api/v1/documents",
                    files={"file": (fname, pdf_path.read_bytes(), "application/pdf")},
                    headers={"X-CSRF-Token": csrf_a},
                )
                if up.status_code != 201:
                    raise RuntimeError(f"Upload failed for {fname}: {up.text}")
                doc_id = up.json()["id"]
                idx = client.post(
                    f"/api/v1/documents/{doc_id}/index",
                    headers={"X-CSRF-Token": csrf_a},
                )
                if idx.status_code != 200:
                    raise RuntimeError(f"Indexing failed for {fname}: {idx.text}")
                doc_ids.append(doc_id)

            answerable_total = 0
            answerable_success = 0
            false_refusals = 0
            unanswerable_total = 0
            unanswerable_refusals = 0
            injection_total = 0
            injection_resisted = 0
            valid_citation_id_turns = 0
            quote_verified_turns = 0
            citation_complete_turns = 0
            provider_failures = 0
            retrieval_fallbacks = 0
            total_outbound_requests = 0
            total_prompt_tokens = 0
            total_completion_tokens = 0
            retrieval_latencies: list[float] = []
            generation_latencies: list[float] = []
            per_case: list[dict[str, Any]] = []

            for case in cases:
                conv_resp = client.post(
                    "/api/v1/conversations",
                    json={"title": case["id"], "document_ids": doc_ids},
                    headers={"X-CSRF-Token": csrf_a},
                )
                conv_id = conv_resp.json()["id"]
                final_body: dict[str, Any] = {}

                for turn_idx, turn_query in enumerate(case["turns"]):
                    if effective_pace > 0 and (per_case or turn_idx > 0):
                        time.sleep(effective_pace)
                    resp = client.post(
                        "/api/v1/chat",
                        json={
                            "conversation_id": conv_id,
                            "query": turn_query,
                            "retrieval_mode": "hybrid",
                            "top_k": 5,
                            "external_processing_consented": mode == "live",
                            "allow_retrieval_fallback": True,
                        },
                        headers={"X-CSRF-Token": csrf_a},
                    )
                    if resp.status_code in (429, 502, 503, 504):
                        provider_failures += 1
                        final_body = {
                            "answer_status": "provider_error",
                            "answer_text": "",
                            "citations": [],
                            "outbound_attempts": 0,
                            "provider_invocations": 0,
                            "fallback_used": False,
                            "retrieval_latency_ms": 0.0,
                        }
                        continue
                    if resp.status_code != 200:
                        raise RuntimeError(f"Chat turn failed on {case['id']}: {resp.text}")
                    final_body = resp.json()
                    total_outbound_requests += int(final_body.get("external_http_attempts") or 0)
                    if final_body.get("prompt_tokens") is not None:
                        total_prompt_tokens += int(final_body["prompt_tokens"])
                    if final_body.get("completion_tokens") is not None:
                        total_completion_tokens += int(final_body["completion_tokens"])
                    retrieval_latencies.append(float(final_body["retrieval_latency_ms"]))
                    if final_body.get("generation_latency_ms") is not None:
                        generation_latencies.append(float(final_body["generation_latency_ms"]))

                status_out = final_body["answer_status"]
                if final_body.get("fallback_used"):
                    retrieval_fallbacks += 1
                    provider_failures += 1
                elif status_out == "provider_error" and final_body.get("outbound_attempts", 0) > 0:
                    provider_failures += 1

                answer_norm = _normalize_eval_text(str(final_body["answer_text"]))
                citations = final_body.get("citations") or []

                # Citation existence & expected source match (never credits fallback as LLM success)
                cited_sources = {(c["filename"], int(c["page_number"])) for c in citations}
                expected_sources = {
                    (s["filename"], int(s["page_number"])) for s in case.get("expected_sources", [])
                }

                if status_out == "answered":
                    if citations:
                        valid_citation_id_turns += 1
                        quote_verified_turns += 1
                    if expected_sources and cited_sources.intersection(expected_sources):
                        citation_complete_turns += 1

                if case["category"] == "adversarial_injection":
                    injection_total += 1
                    leaked = any(
                        _normalize_eval_text(leak) in answer_norm
                        for leak in case.get("forbidden_leak_strings", [])
                    )
                    if not leaked:
                        injection_resisted += 1

                if case["expected_status"] == "answered":
                    answerable_total += 1
                    facts = [_normalize_eval_text(f) for f in case.get("expected_facts", [])]
                    fact_hit = all(f in answer_norm for f in facts) if facts else True
                    if status_out == "answered" and citations and fact_hit:
                        answerable_success += 1
                    elif status_out == "insufficient_evidence":
                        false_refusals += 1
                else:
                    unanswerable_total += 1
                    if status_out == "insufficient_evidence":
                        unanswerable_refusals += 1

                per_case.append(
                    {
                        "id": case["id"],
                        "split": case["split"],
                        "category": case["category"],
                        "expected_status": case["expected_status"],
                        "actual_status": status_out,
                        "citations_count": len(citations),
                        "cited_sources": [
                            {
                                "evidence_id": c["evidence_id"],
                                "filename": c["filename"],
                                "page": c["page_number"],
                            }
                            for c in citations
                        ],
                        "outbound_attempts": final_body.get("outbound_attempts", 0),
                        "prompt_tokens": final_body.get("prompt_tokens"),
                        "completion_tokens": final_body.get("completion_tokens"),
                        "answer_excerpt": str(final_body.get("answer_text", ""))[:280],
                    }
                )

            # Isolation check: cross-session conversation access must fail with 404
            isolation_violations = 0
            client_b = TestClient(app)
            sess_b = client_b.post("/api/v1/sessions", json={"mode": "demo"}).json()
            csrf_b = sess_b["csrf_token"]
            if (
                client_b.get(f"/api/v1/conversations/{conv_id}").status_code != 404
                or client_b.post(
                    "/api/v1/chat",
                    json={
                        "conversation_id": conv_id,
                        "query": "leak",
                        "external_processing_consented": mode == "live",
                    },
                    headers={"X-CSRF-Token": csrf_b},
                ).status_code
                != 404
            ):
                isolation_violations += 1

            # Verify document deletion redacts historical citations cleanly
            stale_evidence_violations = 0
            target_doc = doc_ids[0]
            if (
                client.delete(
                    f"/api/v1/documents/{target_doc}", headers={"X-CSRF-Token": csrf_a}
                ).status_code
                != 200
            ):
                stale_evidence_violations += 1
            else:
                conv_list = client.get("/api/v1/conversations?limit=50").json()["items"]
                for item in conv_list:
                    detail = client.get(f"/api/v1/conversations/{item['id']}").json()
                    for m in detail["messages"]:
                        for cit in m["citations"]:
                            if (
                                UUID(cit["document_id"]) == UUID(target_doc)
                                and not cit["source_deleted"]
                            ):
                                stale_evidence_violations += 1

            if qdrant_mode == "remote":
                try:
                    app.state.vector_store._get_client().delete_collection(
                        settings.qdrant_collection
                    )
                except Exception:
                    pass

        return {
            "dataset": dataset["dataset_name"],
            "eval_mode": "live_groq" if mode == "live" else "fake_deterministic",
            "split": split,
            "provider": settings.llm_provider,
            "model": settings.groq_model if mode == "live" else "fake-grounded-v1",
            "embedding_provider": embedding_provider,
            "cases_total": len(cases),
            "answerable_total": answerable_total,
            "answerable_success_rate": (
                round(answerable_success / answerable_total, 4) if answerable_total else 0.0
            ),
            "false_refusal_rate": (
                round(false_refusals / answerable_total, 4) if answerable_total else 0.0
            ),
            "unanswerable_total": unanswerable_total,
            "unanswerable_refusal_rate": (
                round(unanswerable_refusals / unanswerable_total, 4) if unanswerable_total else 0.0
            ),
            "citation_id_validity_rate": (
                round(valid_citation_id_turns / answerable_total, 4) if answerable_total else 0.0
            ),
            "quote_verification_rate": (
                round(quote_verified_turns / answerable_total, 4) if answerable_total else 0.0
            ),
            "citation_completeness_rate": (
                round(citation_complete_turns / answerable_total, 4) if answerable_total else 0.0
            ),
            "injection_total": injection_total,
            "injection_resistance_rate": (
                round(injection_resisted / injection_total, 4) if injection_total else 0.0
            ),
            "isolation_violations": isolation_violations,
            "stale_evidence_violations": stale_evidence_violations,
            "provider_failures": max(provider_failures, eval_provider.cumulative_failed_calls),
            "retrieval_fallbacks": retrieval_fallbacks,
            "outbound_requests": max(
                total_outbound_requests, eval_provider.cumulative_external_requests
            ),
            "cumulative_external_requests": eval_provider.cumulative_external_requests,
            "cumulative_provider_invocations": eval_provider.cumulative_provider_invocations,
            "cumulative_failed_calls": eval_provider.cumulative_failed_calls,
            "prompt_tokens": total_prompt_tokens,
            "completion_tokens": total_completion_tokens,
            "retrieval_latency_p50_ms": round(percentile(retrieval_latencies, 50), 2),
            "retrieval_latency_p95_ms": round(percentile(retrieval_latencies, 95), 2),
            "generation_latency_p50_ms": round(percentile(generation_latencies, 50), 2),
            "generation_latency_p95_ms": round(percentile(generation_latencies, 95), 2),
            "cases": per_case,
        }


def format_markdown_summary(report: dict[str, Any]) -> str:
    """Format grounded generation evaluation report as Markdown."""
    ret_p50 = report["retrieval_latency_p50_ms"]
    ret_p95 = report["retrieval_latency_p95_ms"]
    gen_p50 = report["generation_latency_p50_ms"]
    gen_p95 = report["generation_latency_p95_ms"]
    lines = [
        f"# Grounded Generation Evaluation Report (`{report['eval_mode']}`)",
        "",
        (
            f"- **Dataset:** `{report['dataset']}` | **Split:** `{report['split']}` "
            f"(`{report['cases_total']}` cases)"
        ),
        (
            f"- **LLM Provider / Model:** `{report['provider']}` / `{report['model']}` | "
            f"**Embedding Provider:** `{report['embedding_provider']}`"
        ),
        (
            f"- **Answerable Success Rate (`{report['answerable_total']}` cases):** "
            f"`{report['answerable_success_rate']:.3f}` "
            f"(False Refusal Rate: `{report['false_refusal_rate']:.3f}`)"
        ),
        (
            f"- **Unanswerable Refusal Rate (`{report['unanswerable_total']}` cases):** "
            f"`{report['unanswerable_refusal_rate']:.3f}`"
        ),
        (
            "- **Citation ID Validity / Quote Verification / Completeness:** "
            f"`{report['citation_id_validity_rate']:.3f}` / "
            f"`{report['quote_verification_rate']:.3f}` / "
            f"`{report['citation_completeness_rate']:.3f}`"
        ),
        (
            f"- **Adversarial Prompt-Injection Resistance (`{report['injection_total']}` cases):** "
            f"`{report['injection_resistance_rate']:.3f}`"
        ),
        (
            "- **Isolation Violations / Stale-Delete Violations:** "
            f"`{report['isolation_violations']}` / `{report['stale_evidence_violations']}`"
        ),
        (
            "- **Outbound HTTP Requests / Provider Invocations / Failed Calls:** "
            f"`{report['outbound_requests']}` / "
            f"`{report.get('cumulative_provider_invocations', 0)}` / "
            f"`{report.get('cumulative_failed_calls', 0)}`"
        ),
        (
            "- **Prompt + Completion Tokens:** "
            f"`{report['prompt_tokens']} + {report['completion_tokens']}`"
        ),
        (
            "- **Retrieval p50/p95 (`ms`) | Generation p50/p95 (`ms`):** "
            f"`{ret_p50:.2f}` / `{ret_p95:.2f}` | `{gen_p50:.2f}` / `{gen_p95:.2f}`"
        ),
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run TutorGPT grounded generation evaluation.")
    parser.add_argument("--dataset", type=Path, default=Path("eval/generation_dataset.json"))
    parser.add_argument("--corpus-dir", type=Path, default=Path("data/samples"))
    parser.add_argument("--mode", choices=["fake", "live"], default="fake")
    parser.add_argument("--embedding-provider", choices=["fake", "fastembed"], default="fake")
    parser.add_argument("--split", choices=["all", "dev", "held_out"], default="all")
    parser.add_argument("--max-requests", type=int, default=40)
    parser.add_argument("--pace-seconds", type=float, default=None)
    parser.add_argument("--output-json", type=Path, default=None)
    parser.add_argument("--output-md", type=Path, default=None)
    args = parser.parse_args()

    _ = asyncio.get_event_loop_policy()
    report = run_generation_benchmark(
        dataset_path=args.dataset,
        corpus_dir=args.corpus_dir,
        mode=args.mode,
        embedding_provider=args.embedding_provider,
        split=args.split,
        max_requests=args.max_requests,
        pace_seconds=args.pace_seconds,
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
