"""Unit and in-memory integration tests for QdrantVectorStore abstraction."""

from uuid import uuid4

import pytest
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams

from backend.app.core.errors import ConfigurationError, DependencyUnavailableError
from backend.app.storage.vector_store import QdrantVectorStore, VectorChunkPoint, stable_point_id


def _unit_vec(index: int, dim: int = 384) -> list[float]:
    vec = [0.0] * dim
    vec[index] = 1.0
    return vec


def test_stable_point_id_is_deterministic_uuid() -> None:
    chunk_id = uuid4()
    first = stable_point_id(chunk_id)
    second = stable_point_id(chunk_id)
    assert first == second
    assert first != stable_point_id(uuid4())


def test_qdrant_memory_collection_payload_minimization_and_scoping() -> None:
    store = QdrantVectorStore(mode="memory", collection_name="test_chunks", dimensions=384)
    session_a = uuid4()
    session_b = uuid4()
    doc_a1 = uuid4()
    doc_a2 = uuid4()
    doc_b1 = uuid4()
    chunk_a1 = uuid4()
    chunk_a2 = uuid4()
    chunk_b1 = uuid4()

    count = store.upsert_document_chunks(
        [
            VectorChunkPoint(chunk_a1, doc_a1, session_a, 1, 0, _unit_vec(0)),
            VectorChunkPoint(chunk_a2, doc_a2, session_a, 2, 0, _unit_vec(1)),
            VectorChunkPoint(chunk_b1, doc_b1, session_b, 1, 0, _unit_vec(0)),
        ],
        embedding_model="BAAI/bge-small-en-v1.5",
        embedding_version="test-rev",
        batch_size=2,
    )
    assert count == 3

    # Verify raw extracted text is NOT stored in Qdrant payload
    raw_points, _ = store._get_client().scroll(
        collection_name="test_chunks",
        with_payload=True,
        limit=10,
    )
    assert len(raw_points) == 3
    for pt in raw_points:
        assert pt.payload is not None
        assert "text" not in pt.payload
        assert set(pt.payload.keys()) == {
            "session_id",
            "document_id",
            "chunk_id",
            "indexing_generation",
            "page_number",
            "chunk_index",
            "embedding_model",
            "embedding_version",
        }

    # Search scoped strictly to session_a + doc_a1 never leaks session_b or doc_a2
    hits = store.search(
        query_vector=_unit_vec(0),
        session_id=session_a,
        allowed_document_ids=[doc_a1],
        limit=5,
    )
    assert [h.chunk_id for h in hits] == [chunk_a1]

    # Document vector deletion affects only target document in target session
    store.delete_document_vectors(session_id=session_a, document_id=doc_a1)
    hits_after_doc_del = store.search(
        query_vector=_unit_vec(0),
        session_id=session_a,
        allowed_document_ids=[doc_a1, doc_a2],
        limit=5,
    )
    assert [h.chunk_id for h in hits_after_doc_del] == [chunk_a2]

    # Session B vector remains untouched until deleted
    hits_b = store.search(
        query_vector=_unit_vec(0),
        session_id=session_b,
        allowed_document_ids=[doc_b1],
        limit=5,
    )
    assert [h.chunk_id for h in hits_b] == [chunk_b1]

    store.delete_session_vectors(session_id=session_b)
    assert (
        store.search(
            query_vector=_unit_vec(0),
            session_id=session_b,
            allowed_document_ids=[doc_b1],
            limit=5,
        )
        == []
    )
    store.close()


def test_model_and_version_filtering_prevents_cross_model_mixing() -> None:
    store = QdrantVectorStore(mode="memory", collection_name="compat_chunks", dimensions=384)
    session_id = uuid4()
    doc_v1 = uuid4()
    doc_v2 = uuid4()
    c1, c2 = uuid4(), uuid4()

    store.upsert_document_chunks(
        [VectorChunkPoint(c1, doc_v1, session_id, 1, 0, _unit_vec(0), indexing_generation=1)],
        embedding_model="BAAI/bge-small-en-v1.5",
        embedding_version="rev-v1",
    )
    store.upsert_document_chunks(
        [VectorChunkPoint(c2, doc_v2, session_id, 1, 0, _unit_vec(0), indexing_generation=1)],
        embedding_model="BAAI/bge-small-en-v1.5",
        embedding_version="rev-v2",
    )

    hits_v2 = store.search(
        query_vector=_unit_vec(0),
        session_id=session_id,
        allowed_document_ids=[doc_v1, doc_v2],
        embedding_model="BAAI/bge-small-en-v1.5",
        embedding_version="rev-v2",
        limit=5,
    )
    assert [h.chunk_id for h in hits_v2] == [c2]
    assert stable_point_id(c1, indexing_generation=1) != stable_point_id(c1, indexing_generation=2)
    store.close()


def test_collection_compatibility_mismatch_raises_without_mutating() -> None:
    client = QdrantClient(location=":memory:")
    client.create_collection(
        collection_name="mismatch_col",
        vectors_config=VectorParams(size=128, distance=Distance.COSINE),
    )
    store = QdrantVectorStore(
        mode="memory",
        collection_name="mismatch_col",
        dimensions=384,
        client=client,
    )
    with pytest.raises(ConfigurationError):
        store.ensure_collection_ready()

    # Incompatible existing collection must NEVER be silently deleted or recreated
    info = client.get_collection("mismatch_col")
    assert info.config.params.vectors.size == 128

    client2 = QdrantClient(location=":memory:")
    client2.create_collection(
        collection_name="metric_col",
        vectors_config=VectorParams(size=384, distance=Distance.EUCLID),
    )
    store2 = QdrantVectorStore(
        mode="memory",
        collection_name="metric_col",
        dimensions=384,
        client=client2,
    )
    with pytest.raises(ConfigurationError):
        store2.ensure_collection_ready()


def test_search_wraps_transport_errors_as_dependency_unavailable() -> None:
    class _BrokenClient:
        def collection_exists(self, _name: str) -> bool:
            return True

        def get_collection(self, _name: str):
            class _Params:
                vectors = VectorParams(size=384, distance=Distance.COSINE)

            class _Cfg:
                params = _Params()

            class _Info:
                config = _Cfg()

            return _Info()

        def query_points(self, **_kwargs):
            raise TimeoutError("qdrant timeout")

    store = QdrantVectorStore(
        mode="memory",
        collection_name="broken",
        dimensions=384,
        client=_BrokenClient(),  # type: ignore[arg-type]
    )
    with pytest.raises(DependencyUnavailableError):
        store.search(
            query_vector=_unit_vec(0),
            session_id=uuid4(),
            allowed_document_ids=[uuid4()],
            limit=5,
        )


def test_pgvector_store_validates_dialect_and_vector_invariants(tmp_path) -> None:
    from backend.app.core.config import Settings
    from backend.app.storage.database import build_db_engine
    from backend.app.storage.pgvector_store import PgVectorStore
    from backend.app.storage.vector_store import VectorStore, build_vector_store

    sqlite_engine = build_db_engine(
        Settings(app_env="test", database_url=f"sqlite:///{(tmp_path / 'bad.db').as_posix()}")
    )
    pg_store = PgVectorStore(db_engine=sqlite_engine, dimensions=384)
    assert isinstance(pg_store, VectorStore)

    with pytest.raises(ConfigurationError):
        pg_store.ensure_collection_ready()

    with pytest.raises(ConfigurationError):
        pg_store.upsert_document_chunks(
            [VectorChunkPoint(uuid4(), uuid4(), uuid4(), 1, 0, [1.0, 0.0])],
            embedding_model="BAAI/bge-small-en-v1.5",
            embedding_version="v1",
        )

    bad_vec = _unit_vec(0)
    bad_vec[1] = float("nan")
    with pytest.raises(ConfigurationError):
        pg_store.search(
            query_vector=bad_vec,
            session_id=uuid4(),
            allowed_document_ids=[uuid4()],
            limit=5,
        )

    # Factory dispatches cleanly without opening connections on creation
    built = build_vector_store(
        Settings(
            app_env="test",
            vector_store_provider="pgvector",
            database_url="postgresql+psycopg://u:p@127.0.0.1:5432/unused",
        )
    )
    assert isinstance(built, PgVectorStore)
    built.close()
    sqlite_engine.dispose()
