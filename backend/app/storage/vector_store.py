"""Qdrant vector store abstraction with compatibility validation and payload filtering."""

import threading
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import NAMESPACE_URL, UUID, uuid5

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    FilterSelector,
    MatchAny,
    MatchValue,
    PayloadSchemaType,
    PointStruct,
    VectorParams,
)

from backend.app.core.config import Settings
from backend.app.core.errors import ConfigurationError, DependencyUnavailableError


@dataclass(frozen=True, slots=True)
class VectorChunkPoint:
    """Minimal vector payload aligned with canonical PostgreSQL chunk IDs."""

    chunk_id: UUID
    document_id: UUID
    session_id: UUID
    page_number: int
    chunk_index: int
    vector: list[float]


@dataclass(frozen=True, slots=True)
class VectorSearchHit:
    """Scored dense candidate returned by Qdrant before PostgreSQL revalidation."""

    chunk_id: UUID
    document_id: UUID
    page_number: int
    chunk_index: int
    score: float


def stable_point_id(chunk_id: UUID) -> str:
    """Derive deterministic UUID point ID from canonical PostgreSQL chunk UUID."""
    return str(uuid5(NAMESPACE_URL, f"tutorgpt:chunk:{chunk_id}"))


class QdrantVectorStore:
    """Qdrant vector store supporting remote HTTP and in-memory test backends."""

    def __init__(
        self,
        *,
        mode: str = "remote",
        url: str = "http://localhost:6333",
        api_key: str | None = None,
        collection_name: str = "tutorgpt_chunks",
        dimensions: int = 384,
        timeout_seconds: float = 5.0,
        client: QdrantClient | None = None,
    ) -> None:
        self.mode = mode
        self.url = url
        self.api_key = api_key
        self.collection_name = collection_name
        self.dimensions = dimensions
        self.timeout_seconds = timeout_seconds
        self._lock = threading.RLock()
        self._client = client
        self._collection_verified = False

    def _get_client(self) -> QdrantClient:
        if self._client is not None:
            return self._client
        with self._lock:
            if self._client is None:
                if self.mode == "memory":
                    self._client = QdrantClient(location=":memory:")
                else:
                    self._client = QdrantClient(
                        url=self.url,
                        api_key=self.api_key,
                        timeout=self.timeout_seconds,
                        check_compatibility=False,
                    )
            return self._client

    def ensure_collection_ready(self) -> None:
        """Create collection + payload indexes if missing, or validate compatibility."""
        if self._collection_verified:
            return
        with self._lock:
            if self._collection_verified:
                return
            client = self._get_client()
            try:
                exists = client.collection_exists(self.collection_name)
                if not exists:
                    client.create_collection(
                        collection_name=self.collection_name,
                        vectors_config=VectorParams(
                            size=self.dimensions,
                            distance=Distance.COSINE,
                        ),
                    )
                    if self.mode != "memory":
                        client.create_payload_index(
                            collection_name=self.collection_name,
                            field_name="session_id",
                            field_schema=PayloadSchemaType.KEYWORD,
                        )
                        client.create_payload_index(
                            collection_name=self.collection_name,
                            field_name="document_id",
                            field_schema=PayloadSchemaType.KEYWORD,
                        )
                else:
                    info = client.get_collection(self.collection_name)
                    vectors_cfg = info.config.params.vectors
                    if not isinstance(vectors_cfg, VectorParams):
                        raise ConfigurationError(
                            "Existing Qdrant collection vector configuration is incompatible."
                        )
                    if (
                        vectors_cfg.size != self.dimensions
                        or vectors_cfg.distance != Distance.COSINE
                    ):
                        raise ConfigurationError(
                            "Existing Qdrant collection dimensions or distance metric mismatch "
                            f"(expected size={self.dimensions}, cosine)."
                        )
                self._collection_verified = True
            except ConfigurationError:
                raise
            except Exception as exc:
                raise DependencyUnavailableError(
                    "Vector database collection verification failed."
                ) from exc

    def upsert_document_chunks(
        self,
        chunks: Sequence[VectorChunkPoint],
        *,
        embedding_model: str,
        embedding_version: str,
        batch_size: int = 16,
    ) -> int:
        """Upsert normalized chunk vectors in batches with minimal metadata payload."""
        if not chunks:
            return 0
        self.ensure_collection_ready()
        client = self._get_client()

        upserted = 0
        try:
            for start in range(0, len(chunks), batch_size):
                batch = chunks[start : start + batch_size]
                points = [
                    PointStruct(
                        id=stable_point_id(item.chunk_id),
                        vector=item.vector,
                        payload={
                            "session_id": str(item.session_id),
                            "document_id": str(item.document_id),
                            "chunk_id": str(item.chunk_id),
                            "page_number": item.page_number,
                            "chunk_index": item.chunk_index,
                            "embedding_model": embedding_model,
                            "embedding_version": embedding_version,
                        },
                    )
                    for item in batch
                ]
                client.upsert(
                    collection_name=self.collection_name,
                    points=points,
                    wait=True,
                )
                upserted += len(points)
        except ConfigurationError:
            raise
        except Exception as exc:
            raise DependencyUnavailableError("Vector database upsert failed.") from exc
        return upserted

    def search(
        self,
        *,
        query_vector: Sequence[float],
        session_id: UUID,
        allowed_document_ids: Sequence[UUID],
        limit: int = 20,
        timeout_seconds: float | None = None,
    ) -> list[VectorSearchHit]:
        """Search Qdrant strictly scoped to session_id and allowed_document_ids."""
        if not allowed_document_ids or limit <= 0:
            return []

        self.ensure_collection_ready()
        client = self._get_client()

        query_filter = Filter(
            must=[
                FieldCondition(key="session_id", match=MatchValue(value=str(session_id))),
                FieldCondition(
                    key="document_id",
                    match=MatchAny(any=[str(doc_id) for doc_id in allowed_document_ids]),
                ),
            ]
        )
        try:
            response = client.query_points(
                collection_name=self.collection_name,
                query=list(query_vector),
                query_filter=query_filter,
                limit=limit,
                with_payload=True,
                with_vectors=False,
                timeout=int(max(1, round(timeout_seconds or self.timeout_seconds))),
            )
        except ConfigurationError:
            raise
        except Exception as exc:
            raise DependencyUnavailableError("Vector search request failed.") from exc

        hits: list[VectorSearchHit] = []
        for point in response.points:
            payload = point.payload or {}
            try:
                hits.append(
                    VectorSearchHit(
                        chunk_id=UUID(str(payload["chunk_id"])),
                        document_id=UUID(str(payload["document_id"])),
                        page_number=int(payload["page_number"]),
                        chunk_index=int(payload["chunk_index"]),
                        score=float(point.score),
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue

        hits.sort(key=lambda h: (-h.score, h.page_number, h.chunk_index, str(h.chunk_id)))
        return hits

    def delete_document_vectors(self, *, session_id: UUID, document_id: UUID) -> None:
        """Delete all vectors matching (session_id, document_id)."""
        self._delete_by_filter(
            Filter(
                must=[
                    FieldCondition(key="session_id", match=MatchValue(value=str(session_id))),
                    FieldCondition(key="document_id", match=MatchValue(value=str(document_id))),
                ]
            )
        )

    def delete_session_vectors(self, *, session_id: UUID) -> None:
        """Delete all vectors belonging to session_id."""
        self._delete_by_filter(
            Filter(must=[FieldCondition(key="session_id", match=MatchValue(value=str(session_id)))])
        )

    def _delete_by_filter(self, qdrant_filter: Filter) -> None:
        client = self._get_client()
        try:
            if not client.collection_exists(self.collection_name):
                return
            client.delete(
                collection_name=self.collection_name,
                points_selector=FilterSelector(filter=qdrant_filter),
                wait=True,
            )
        except Exception as exc:
            raise DependencyUnavailableError("Vector deletion failed.") from exc

    def close(self) -> None:
        """Close underlying Qdrant client cleanly."""
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass


def build_vector_store(settings: Settings) -> QdrantVectorStore:
    """Create configured QdrantVectorStore without opening network sockets on import."""
    return QdrantVectorStore(
        mode=settings.qdrant_mode,
        url=settings.qdrant_url,
        api_key=settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None,
        collection_name=settings.qdrant_collection,
        dimensions=settings.embedding_dimensions,
        timeout_seconds=settings.qdrant_timeout_seconds,
    )
