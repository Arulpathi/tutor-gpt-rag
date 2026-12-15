"""Transparent Okapi BM25 lexical retrieval with bounded session-scoped caching."""

import math
import re
import threading
from collections import Counter, OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*")
_SPLIT_DELIM_RE = re.compile(r"[-_.]")


def tokenize_lexical(text: str) -> list[str]:
    """Tokenize text while preserving course codes, acronyms, numbers, and sub-parts."""
    tokens: list[str] = []
    for match in _TOKEN_RE.findall(text.lower()):
        tokens.append(match)
        if any(sep in match for sep in ("-", "_", ".")):
            parts = [p for p in _SPLIT_DELIM_RE.split(match) if p]
            if len(parts) > 1:
                tokens.extend(parts)
    return tokens


@dataclass(frozen=True, slots=True)
class BM25CorpusEntry:
    """Canonical chunk entry indexed in a session BM25 index."""

    chunk_id: UUID
    document_id: UUID
    page_number: int
    chunk_index: int
    text: str


@dataclass(frozen=True, slots=True)
class BM25SearchHit:
    """Scored lexical hit returned by BM25."""

    chunk_id: UUID
    document_id: UUID
    page_number: int
    chunk_index: int
    score: float


class BM25Index:
    """Pure-Python Okapi BM25 index over canonical chunk entries."""

    def __init__(
        self,
        entries: Sequence[BM25CorpusEntry],
        *,
        k1: float = 1.5,
        b: float = 0.75,
    ) -> None:
        self.entries = list(entries)
        self.k1 = k1
        self.b = b
        self._doc_freqs: list[Counter[str]] = []
        self._doc_lengths: list[int] = []
        self._df: Counter[str] = Counter()

        for entry in self.entries:
            toks = tokenize_lexical(entry.text)
            tf = Counter(toks)
            self._doc_freqs.append(tf)
            self._doc_lengths.append(len(toks))
            for term in tf:
                self._df[term] += 1

        n_docs = len(self.entries)
        self._avgdl = (sum(self._doc_lengths) / n_docs) if n_docs > 0 else 1.0
        self._idf: dict[str, float] = {
            term: math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5)) for term, df in self._df.items()
        }

    def search(
        self,
        query: str,
        *,
        allowed_document_ids: set[UUID],
        limit: int = 20,
    ) -> list[BM25SearchHit]:
        """Score allowed chunks for query and return deterministic ranked hits."""
        if not self.entries or not allowed_document_ids or limit <= 0:
            return []

        q_tokens = tokenize_lexical(query)
        if not q_tokens:
            return []

        hits: list[BM25SearchHit] = []
        for idx, entry in enumerate(self.entries):
            if entry.document_id not in allowed_document_ids:
                continue
            tf_map = self._doc_freqs[idx]
            dl = self._doc_lengths[idx]
            if dl == 0:
                continue
            score = 0.0
            for term in q_tokens:
                tf = tf_map.get(term, 0)
                if tf == 0:
                    continue
                idf = self._idf.get(term, 0.0)
                denom = tf + self.k1 * (1.0 - self.b + self.b * (dl / self._avgdl))
                score += idf * ((tf * (self.k1 + 1.0)) / denom)

            if score > 0.0:
                hits.append(
                    BM25SearchHit(
                        chunk_id=entry.chunk_id,
                        document_id=entry.document_id,
                        page_number=entry.page_number,
                        chunk_index=entry.chunk_index,
                        score=score,
                    )
                )

        hits.sort(key=lambda h: (-h.score, h.page_number, h.chunk_index, str(h.chunk_id)))
        return hits[:limit]


@dataclass(frozen=True, slots=True)
class _CachedSessionIndex:
    version_key: tuple[tuple[str, str, int], ...]
    index: BM25Index


class SessionBM25Cache:
    """Bounded LRU session-scoped BM25 cache with explicit invalidation."""

    def __init__(
        self,
        *,
        max_cached_sessions: int = 100,
        max_chunks_per_session: int = 3000,
    ) -> None:
        self._max_cached_sessions = max_cached_sessions
        self._max_chunks_per_session = max_chunks_per_session
        self._lock = threading.Lock()
        self._cache: OrderedDict[UUID, _CachedSessionIndex] = OrderedDict()

    @property
    def cached_session_count(self) -> int:
        with self._lock:
            return len(self._cache)

    def get_if_fresh(
        self,
        session_id: UUID,
        *,
        version_key: tuple[tuple[str, str, int], ...],
    ) -> BM25Index | None:
        with self._lock:
            cached = self._cache.get(session_id)
            if cached is not None and cached.version_key == version_key:
                self._cache.move_to_end(session_id)
                return cached.index
            return None

    def put(
        self,
        session_id: UUID,
        *,
        version_key: tuple[tuple[str, str, int], ...],
        entries: Sequence[BM25CorpusEntry],
    ) -> BM25Index:
        bounded_entries = entries[: self._max_chunks_per_session]
        index = BM25Index(bounded_entries)
        with self._lock:
            self._cache[session_id] = _CachedSessionIndex(version_key=version_key, index=index)
            self._cache.move_to_end(session_id)
            while len(self._cache) > self._max_cached_sessions:
                self._cache.popitem(last=False)
        return index

    def invalidate_session(self, session_id: UUID) -> None:
        with self._lock:
            self._cache.pop(session_id, None)
