"""Embedding provider interface, FastEmbed CPU ONNX implementation, and fake test provider."""

import hashlib
import math
import re
import threading
from abc import ABC, abstractmethod
from collections.abc import Sequence

from backend.app.core.config import Settings
from backend.app.core.errors import AppError, UnprocessableEntityError
from backend.app.ingestion.chunker import get_bge_tokenizer

_FAKE_TOKEN_RE = re.compile(r"[a-z0-9]+")


def apply_query_prefix(query: str, prefix: str) -> str:
    """Apply retrieval query instruction once without double-prefixing."""
    cleaned = query.strip()
    if not cleaned:
        raise UnprocessableEntityError("Query text cannot be empty.", error_code="EMPTY_QUERY")
    if prefix and not cleaned.startswith(prefix):
        return f"{prefix}{cleaned}"
    return cleaned


def validate_token_budget(text: str, *, max_tokens: int) -> int:
    """Validate input length against model max_input_tokens to avoid silent truncation."""
    tokenizer = get_bge_tokenizer()
    token_count = len(tokenizer.encode(text, add_special_tokens=True).ids)
    if token_count > max_tokens:
        raise UnprocessableEntityError(
            f"Input text exceeds embedding model token limit ({token_count} > {max_tokens}).",
            error_code="INPUT_TOKEN_LIMIT_EXCEEDED",
        )
    return token_count


def validate_and_normalize_vectors(
    raw_vectors: Sequence[Sequence[float]],
    *,
    expected_dim: int,
) -> list[list[float]]:
    """Validate finite numeric values, exact dimensionality, and L2 unit normalization."""
    normalized: list[list[float]] = []
    for raw_vec in raw_vectors:
        if len(raw_vec) != expected_dim:
            raise AppError(
                f"Embedding dimension mismatch: expected {expected_dim}, got {len(raw_vec)}.",
                error_code="INVALID_EMBEDDING_VECTOR",
            )
        floats = [float(x) for x in raw_vec]
        if not all(math.isfinite(x) for x in floats):
            raise AppError(
                "Embedding output contains non-finite values.",
                error_code="INVALID_EMBEDDING_VECTOR",
            )
        norm = math.sqrt(sum(x * x for x in floats))
        if norm <= 0.0 or not math.isfinite(norm):
            raise AppError(
                "Embedding output has zero or invalid norm.",
                error_code="INVALID_EMBEDDING_VECTOR",
            )
        normalized.append([x / norm for x in floats])
    return normalized


class EmbeddingProvider(ABC):
    """Abstract embedding provider interface."""

    model_name: str
    model_version: str
    dimensions: int

    @abstractmethod
    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed document passages with token validation and L2 normalization."""

    @abstractmethod
    def embed_query(self, query: str) -> list[float]:
        """Embed a single retrieval query applying model query instruction once."""


class FastEmbedEmbeddingProvider(EmbeddingProvider):
    """CPU-compatible ONNX FastEmbed provider with lazy initialization and HF revision pinning."""

    def __init__(
        self,
        *,
        model_name: str = "BAAI/bge-small-en-v1.5",
        model_version: str = (
            "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a:aa8f8b060edb00e03bfdd08813a2949946c8ba55"
        ),
        onnx_repo: str = "Qdrant/bge-small-en-v1.5-onnx-Q",
        onnx_revision: str = "aa8f8b060edb00e03bfdd08813a2949946c8ba55",
        dimensions: int = 384,
        batch_size: int = 16,
        max_input_tokens: int = 512,
        query_prefix: str = "Represent this sentence for searching relevant passages: ",
        cache_dir: str | None = None,
        threads: int | None = 1,
    ) -> None:
        self.model_name = model_name
        self.model_version = model_version
        self.onnx_repo = onnx_repo
        self.onnx_revision = onnx_revision
        self.dimensions = dimensions
        self.batch_size = batch_size
        self.max_input_tokens = max_input_tokens
        self.query_prefix = query_prefix
        self.cache_dir = cache_dir
        self.threads = threads
        self._lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._embedder: object | None = None

    def _get_embedder(self):
        if self._embedder is not None:
            return self._embedder
        with self._lock:
            if self._embedder is None:
                from fastembed import TextEmbedding

                kwargs: dict[str, object] = {"model_name": self.model_name}
                if self.cache_dir:
                    kwargs["cache_dir"] = self.cache_dir
                if self.threads is not None:
                    kwargs["threads"] = self.threads
                if self.onnx_repo and self.onnx_revision:
                    from huggingface_hub import snapshot_download

                    try:
                        pinned_dir = snapshot_download(
                            repo_id=self.onnx_repo,
                            revision=self.onnx_revision,
                            cache_dir=self.cache_dir,
                            token=False,
                            local_files_only=True,
                        )
                    except FileNotFoundError:
                        pinned_dir = snapshot_download(
                            repo_id=self.onnx_repo,
                            revision=self.onnx_revision,
                            cache_dir=self.cache_dir,
                            token=False,
                        )
                    kwargs["specific_model_path"] = pinned_dir
                    kwargs["local_files_only"] = True
                self._embedder = TextEmbedding(**kwargs)
            return self._embedder

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        for text in texts:
            validate_token_budget(text, max_tokens=self.max_input_tokens)
        embedder = self._get_embedder()
        with self._infer_lock:
            raw_vecs = [
                vec.tolist()
                for vec in embedder.passage_embed(list(texts), batch_size=self.batch_size)
            ]
        return validate_and_normalize_vectors(raw_vecs, expected_dim=self.dimensions)

    def embed_query(self, query: str) -> list[float]:
        prefixed = apply_query_prefix(query, self.query_prefix)
        validate_token_budget(prefixed, max_tokens=self.max_input_tokens)
        embedder = self._get_embedder()
        with self._infer_lock:
            raw_vecs = [vec.tolist() for vec in embedder.query_embed(prefixed)]
        validated = validate_and_normalize_vectors(raw_vecs, expected_dim=self.dimensions)
        return validated[0]


class FakeEmbeddingProvider(EmbeddingProvider):
    """Deterministic zero-download embedding provider for tests and offline CI."""

    def __init__(
        self,
        *,
        model_name: str = "BAAI/bge-small-en-v1.5",
        model_version: str = "fake-v1",
        dimensions: int = 384,
        max_input_tokens: int = 512,
        query_prefix: str = "Represent this sentence for searching relevant passages: ",
    ) -> None:
        self.model_name = model_name
        self.model_version = model_version
        self.dimensions = dimensions
        self.max_input_tokens = max_input_tokens
        self.query_prefix = query_prefix

    def _project(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        tokens = _FAKE_TOKEN_RE.findall(text.lower())
        if not tokens:
            vec[0] = 1.0
            return vec
        features = list(tokens)
        for tok in tokens:
            if len(tok) >= 4:
                for i in range(len(tok) - 2):
                    features.append(tok[i : i + 3])
        for feat in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign
        return vec

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        for text in texts:
            validate_token_budget(text, max_tokens=self.max_input_tokens)
        raw = [self._project(text) for text in texts]
        return validate_and_normalize_vectors(raw, expected_dim=self.dimensions)

    def embed_query(self, query: str) -> list[float]:
        prefixed = apply_query_prefix(query, self.query_prefix)
        validate_token_budget(prefixed, max_tokens=self.max_input_tokens)
        # Project core query tokens cleanly so semantic token overlap works deterministically.
        raw = [self._project(query)]
        return validate_and_normalize_vectors(raw, expected_dim=self.dimensions)[0]


def build_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """Build configured embedding provider without downloading weights at import time."""
    if settings.embedding_provider == "fake":
        return FakeEmbeddingProvider(
            model_name=settings.embedding_model,
            dimensions=settings.embedding_dimensions,
            max_input_tokens=settings.model_max_input_tokens,
            query_prefix=settings.embedding_query_prefix,
        )
    return FastEmbedEmbeddingProvider(
        model_name=settings.embedding_model,
        model_version=f"{settings.embedding_model_revision}:{settings.embedding_onnx_revision}",
        onnx_repo=settings.embedding_onnx_repo,
        onnx_revision=settings.embedding_onnx_revision,
        dimensions=settings.embedding_dimensions,
        batch_size=settings.embedding_batch_size,
        max_input_tokens=settings.model_max_input_tokens,
        query_prefix=settings.embedding_query_prefix,
        cache_dir=settings.embedding_cache_dir,
    )
