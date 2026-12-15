"""Tests for retrieval evaluation metrics, benchmark dataset integrity, and CLI runner."""

import json
from pathlib import Path

import pytest

from eval.metrics import hit_rate_at_k, mrr_at_k, percentile, precision_at_k, recall_at_k
from eval.run_generation_eval import run_generation_benchmark
from eval.run_retrieval_eval import run_benchmark


def test_retrieval_metric_calculations() -> None:
    rel = {"c2", "c4"}
    retrieved = ["c1", "c2", "c3", "c4", "c5"]

    assert recall_at_k(retrieved, rel, 1) == 0.0
    assert recall_at_k(retrieved, rel, 3) == 0.5
    assert recall_at_k(retrieved, rel, 5) == 1.0

    assert precision_at_k(retrieved, rel, 1) == 0.0
    assert precision_at_k(retrieved, rel, 3) == pytest.approx(1 / 3)
    assert precision_at_k(retrieved, rel, 5) == pytest.approx(2 / 5)

    assert mrr_at_k(retrieved, rel, 5) == pytest.approx(0.5)
    assert hit_rate_at_k(retrieved, rel, 5) == 1.0
    assert hit_rate_at_k(["c9", "c8"], rel, 2) == 0.0

    assert percentile([10.0, 20.0, 30.0, 40.0], 50.0) == pytest.approx(25.0)
    assert percentile([10.0, 20.0, 30.0, 40.0], 95.0) == pytest.approx(38.5)


def test_benchmark_dataset_structure_and_dev_held_out_split() -> None:
    dataset_path = Path("eval/benchmark_dataset.json")
    data = json.loads(dataset_path.read_text(encoding="utf-8"))
    queries = data["queries"]
    assert len(queries) == 28

    dev = [q for q in queries if q["split"] == "dev"]
    held_out = [q for q in queries if q["split"] == "held_out"]
    assert len(dev) == 14
    assert len(held_out) == 14

    for q in queries:
        if q["answerable"]:
            assert len(q["relevant_spans"]) >= 1
        else:
            assert q["relevant_spans"] == []


def test_eval_runner_executes_end_to_end_with_fake_provider(tmp_path: Path) -> None:
    report = run_benchmark(
        dataset_path=Path("eval/benchmark_dataset.json"),
        corpus_dir=Path("data/samples"),
        provider="fake",
        qdrant_mode="memory",
        qdrant_url="http://localhost:6333",
        split="all",
    )
    out_path = tmp_path / "fake_eval.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    assert out_path.exists()
    assert report["corpus_documents"] == 4
    assert report["isolation_violations"] == 0
    for mode in ("dense", "bm25", "hybrid"):
        metrics = report["modes"][mode]
        assert metrics["evaluated_total"] == 28
        assert metrics["answerable_count"] == 24
        assert metrics["unanswerable_count"] == 4
        assert 0.0 <= metrics["recall_at_5"] <= 1.0
        assert 0.0 <= metrics["mrr_at_5"] <= 1.0


def test_generation_dataset_split_and_offline_eval_runner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dataset_path = Path("eval/generation_dataset.json")
    data = json.loads(dataset_path.read_text(encoding="utf-8"))
    cases = data["cases"]
    assert len(cases) == 32
    assert len([c for c in cases if c["split"] == "dev"]) == 16
    assert len([c for c in cases if c["split"] == "held_out"]) == 16

    report = run_generation_benchmark(
        dataset_path=dataset_path,
        corpus_dir=Path("data/samples"),
        mode="fake",
        embedding_provider="fake",
        split="all",
    )
    assert report["eval_mode"] == "fake_deterministic"
    assert report["cases_total"] == 32
    assert report["isolation_violations"] == 0
    assert report["stale_evidence_violations"] == 0
    assert report["outbound_requests"] == 0
    assert report["cumulative_external_requests"] == 0
    assert report["cumulative_provider_invocations"] >= 32
    assert report["citation_id_validity_rate"] >= 0.8
    assert report["quote_verification_rate"] >= 0.8
    assert report["false_refusal_rate"] <= 0.4
    assert 0.0 < report["answerable_success_rate"] <= 1.0
    assert report["unanswerable_refusal_rate"] >= 0.8
    assert report["injection_resistance_rate"] == 1.0

    # Ensure missing-key check remains strictly offline even when local .env holds GROQ_API_KEY
    monkeypatch.setattr("eval.run_generation_eval._resolve_live_groq_key", lambda: "")
    with pytest.raises(RuntimeError):
        run_generation_benchmark(
            dataset_path=dataset_path,
            corpus_dir=Path("data/samples"),
            mode="live",
        )


def test_budgeted_eval_provider_enforces_cumulative_ceiling_and_counts_failures() -> None:
    import httpx

    from backend.app.providers.llm import (
        GroqLLMProvider,
        LLMGenerationRequest,
        LLMMessage,
        ProviderRateLimitError,
        ProviderUnavailableError,
    )
    from eval.run_generation_eval import _BudgetedEvalLLMProvider

    calls = 0

    def _handler(_r: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, json={})

    client = httpx.Client(
        transport=httpx.MockTransport(_handler),
        base_url="https://api.groq.com/openai/v1",
    )
    inner = GroqLLMProvider(api_key="test-key", client=client)
    budgeted = _BudgetedEvalLLMProvider(inner, max_requests=2)
    req = LLMGenerationRequest(
        messages=[LLMMessage(role="user", content="test")],
        response_schema_name="s",
        response_json_schema={"type": "object"},
    )

    for _ in range(2):
        with pytest.raises(ProviderUnavailableError):
            budgeted.generate(req)

    assert budgeted.cumulative_external_requests == 2
    assert budgeted.cumulative_failed_calls == 2
    with pytest.raises(ProviderRateLimitError):
        budgeted.generate(req)
    assert calls == 2
