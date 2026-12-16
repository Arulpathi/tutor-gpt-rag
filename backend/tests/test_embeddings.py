"""Unit tests for modular embedding provider interface, normalization, and safety guards."""

import math
from pathlib import Path

import pytest

from backend.app.core.config import Settings
from backend.app.core.errors import AppError, UnprocessableEntityError
from backend.app.providers.embeddings import (
    FakeEmbeddingProvider,
    FastEmbedEmbeddingProvider,
    apply_query_prefix,
    build_embedding_provider,
    validate_and_normalize_vectors,
    validate_token_budget,
)


def test_fake_embedding_provider_produces_normalized_384d_vectors() -> None:
    provider = FakeEmbeddingProvider()
    vectors = provider.embed_passages(
        [
            "CS204-FICT covers Reciprocal Rank Fusion with k = 60.",
            "BM25 lexical scoring preserves exact identifiers like ERR_TOKEN_BUDGET.",
        ]
    )
    assert len(vectors) == 2
    for vec in vectors:
        assert len(vec) == 384
        assert all(math.isfinite(x) for x in vec)
        norm = math.sqrt(sum(x * x for x in vec))
        assert norm == pytest.approx(1.0, rel=1e-6)

    q_vec = provider.embed_query("Reciprocal Rank Fusion k = 60")
    assert len(q_vec) == 384
    assert math.sqrt(sum(x * x for x in q_vec)) == pytest.approx(1.0, rel=1e-6)
    # Deterministic across repeated calls
    assert provider.embed_query("Reciprocal Rank Fusion k = 60") == q_vec


def test_apply_query_prefix_prevents_double_prefix_and_rejects_empty() -> None:
    prefix = "Represent this sentence for searching relevant passages: "
    once = apply_query_prefix("What is RRF?", prefix)
    assert once == f"{prefix}What is RRF?"
    twice = apply_query_prefix(once, prefix)
    assert twice == once

    with pytest.raises(UnprocessableEntityError) as exc_info:
        apply_query_prefix("   ", prefix)
    assert exc_info.value.error_code == "EMPTY_QUERY"


def test_validate_token_budget_rejects_oversized_input() -> None:
    assert validate_token_budget("short technical query", max_tokens=512) < 20
    oversized = " ".join(["token"] * 600)
    with pytest.raises(UnprocessableEntityError) as exc_info:
        validate_token_budget(oversized, max_tokens=512)
    assert exc_info.value.error_code == "INPUT_TOKEN_LIMIT_EXCEEDED"

    provider = FakeEmbeddingProvider(max_input_tokens=64)
    with pytest.raises(UnprocessableEntityError):
        provider.embed_passages([" ".join(["word"] * 120)])


def test_validate_and_normalize_vectors_rejects_bad_dim_nan_inf_and_zero_norm() -> None:
    with pytest.raises(AppError) as dim_exc:
        validate_and_normalize_vectors([[0.1, 0.2]], expected_dim=384)
    assert dim_exc.value.error_code == "INVALID_EMBEDDING_VECTOR"

    bad_nan = [0.0] * 384
    bad_nan[0] = float("nan")
    with pytest.raises(AppError):
        validate_and_normalize_vectors([bad_nan], expected_dim=384)

    bad_inf = [0.0] * 384
    bad_inf[0] = float("inf")
    with pytest.raises(AppError):
        validate_and_normalize_vectors([bad_inf], expected_dim=384)

    with pytest.raises(AppError):
        validate_and_normalize_vectors([[0.0] * 384], expected_dim=384)


def test_fastembed_provider_lazy_init_and_batched_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import fastembed

    init_calls: list[dict[str, object]] = []
    passage_batches: list[int | None] = []
    query_inputs: list[str] = []

    class _FakeArray:
        def __init__(self, values: list[float]) -> None:
            self._values = values

        def tolist(self) -> list[float]:
            return list(self._values)

    class _FakeTextEmbedding:
        def __init__(self, **kwargs: object) -> None:
            init_calls.append(kwargs)

        def passage_embed(self, texts: list[str], batch_size: int | None = None):
            passage_batches.append(batch_size)
            return [_FakeArray([2.0] + [0.0] * 383) for _ in texts]

        def query_embed(self, query: str):
            query_inputs.append(query)
            return [_FakeArray([0.0, 3.0] + [0.0] * 382)]

    monkeypatch.setattr(fastembed, "TextEmbedding", _FakeTextEmbedding)

    import huggingface_hub

    snapshot_calls: list[dict[str, object]] = []

    def _fake_snapshot_download(**kwargs: object) -> str:
        snapshot_calls.append(kwargs)
        return "/tmp/fastembed-cache/pinned-snapshot"

    monkeypatch.setattr(huggingface_hub, "snapshot_download", _fake_snapshot_download)

    provider = FastEmbedEmbeddingProvider(
        cache_dir=str(Path("/tmp/fastembed-cache")),
        batch_size=8,
    )
    # Zero initialization happens until actual embedding call
    assert init_calls == []
    assert snapshot_calls == []

    vecs = provider.embed_passages(["passage one", "passage two"])
    assert len(snapshot_calls) == 1
    assert snapshot_calls[0]["repo_id"] == "Qdrant/bge-small-en-v1.5-onnx-Q"
    assert snapshot_calls[0]["revision"] == "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
    assert len(init_calls) == 1
    assert init_calls[0]["model_name"] == "BAAI/bge-small-en-v1.5"
    assert init_calls[0]["specific_model_path"] == "/tmp/fastembed-cache/pinned-snapshot"
    assert init_calls[0]["local_files_only"] is True
    assert passage_batches == [8]
    assert vecs[0][0] == pytest.approx(1.0)

    qvec = provider.embed_query("search concept")
    assert query_inputs == [
        "Represent this sentence for searching relevant passages: search concept"
    ]
    assert qvec[1] == pytest.approx(1.0)
    # Embedder instance is reused cleanly
    assert len(init_calls) == 1


def test_build_embedding_provider_factory() -> None:
    fake_settings = Settings(app_env="test", embedding_provider="fake")
    assert isinstance(build_embedding_provider(fake_settings), FakeEmbeddingProvider)

    real_settings = Settings(app_env="test", embedding_provider="fastembed")
    assert isinstance(build_embedding_provider(real_settings), FastEmbedEmbeddingProvider)


def test_fastembed_provider_serializes_concurrent_inference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    import fastembed
    import huggingface_hub

    active_calls = 0
    guard_lock = threading.Lock()

    class _FakeArray:
        def __init__(self, values: list[float]) -> None:
            self._values = values

        def tolist(self) -> list[float]:
            return list(self._values)

    class _NonReentrantTextEmbedding:
        def __init__(self, **kwargs: object) -> None:
            del kwargs

        def passage_embed(self, texts: list[str], batch_size: int | None = None):
            del batch_size
            nonlocal active_calls
            with guard_lock:
                if active_calls > 0:
                    raise RuntimeError("Already borrowed")
                active_calls += 1
            try:
                time.sleep(0.02)
                return [_FakeArray([1.0] + [0.0] * 383) for _ in texts]
            finally:
                with guard_lock:
                    active_calls -= 1

        def query_embed(self, query: str):
            del query
            nonlocal active_calls
            with guard_lock:
                if active_calls > 0:
                    raise RuntimeError("Already borrowed")
                active_calls += 1
            try:
                time.sleep(0.02)
                return [_FakeArray([1.0] + [0.0] * 383)]
            finally:
                with guard_lock:
                    active_calls -= 1

    monkeypatch.setattr(fastembed, "TextEmbedding", _NonReentrantTextEmbedding)
    monkeypatch.setattr(
        huggingface_hub,
        "snapshot_download",
        lambda **_kwargs: "/tmp/fastembed-cache/pinned-snapshot",
    )

    provider = FastEmbedEmbeddingProvider(cache_dir="/tmp/fastembed-cache")
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(provider.embed_query, f"query {idx}") for idx in range(6)]
        results = [fut.result() for fut in futures]

    assert len(results) == 6
    assert all(len(vec) == 384 for vec in results)
