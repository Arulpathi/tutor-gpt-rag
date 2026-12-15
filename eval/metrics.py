"""Deterministic retrieval evaluation metric calculations."""

import math
from collections.abc import Sequence


def recall_at_k(retrieved_ids: Sequence[str], relevant_ids: set[str], k: int) -> float:
    """Fraction of relevant items recovered in top-k; requires non-empty relevant_ids."""
    if not relevant_ids:
        raise ValueError("recall_at_k requires at least one relevant item")
    if k <= 0:
        return 0.0
    top_k = set(retrieved_ids[:k])
    return len(top_k & relevant_ids) / len(relevant_ids)


def precision_at_k(retrieved_ids: Sequence[str], relevant_ids: set[str], k: int) -> float:
    """Fraction of top-k items (over k denominator) that are relevant."""
    if k <= 0:
        return 0.0
    top_k = retrieved_ids[:k]
    hits = sum(1 for item_id in top_k if item_id in relevant_ids)
    return hits / k


def mrr_at_k(retrieved_ids: Sequence[str], relevant_ids: set[str], k: int) -> float:
    """Reciprocal rank (1-based) of first relevant item within top-k, else 0.0."""
    if not relevant_ids or k <= 0:
        return 0.0
    for rank, item_id in enumerate(retrieved_ids[:k], start=1):
        if item_id in relevant_ids:
            return 1.0 / rank
    return 0.0


def hit_rate_at_k(retrieved_ids: Sequence[str], relevant_ids: set[str], k: int) -> float:
    """1.0 if at least one relevant item appears in top-k, else 0.0."""
    if not relevant_ids or k <= 0:
        return 0.0
    return 1.0 if any(item_id in relevant_ids for item_id in retrieved_ids[:k]) else 0.0


def percentile(values: Sequence[float], pct: float) -> float:
    """Compute linear-interpolated percentile (0..100) for non-empty sequence."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    pos = (pct / 100.0) * (len(ordered) - 1)
    lower = math.floor(pos)
    upper = math.ceil(pos)
    if lower == upper:
        return float(ordered[lower])
    frac = pos - lower
    return float(ordered[lower] * (1.0 - frac) + ordered[upper] * frac)
