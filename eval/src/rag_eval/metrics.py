"""Retrieval metrics over ranked ``doc_id`` lists, one entry per retrieved chunk (PLAN.md §6.2).

``k`` counts chunks, as in the real top-k. Chunks of one document count once: the question is whether the
right *article* was found. The KB deliberately states each fact in several articles, so ``relevant``
usually holds more than one doc.
"""
import math
from collections.abc import Sequence


def _first_hits(ranked: Sequence[str], relevant: set[str], k: int) -> list[int]:
    """1-based chunk positions (within the top k) where each relevant doc appears for the first time."""
    seen: set[str] = set()
    positions = []
    for position, doc_id in enumerate(ranked[:k], start=1):
        if doc_id in relevant and doc_id not in seen:
            seen.add(doc_id)
            positions.append(position)
    return positions


def _require(relevant: set[str]) -> None:
    if not relevant:
        raise ValueError("a question without relevant documents cannot be scored for retrieval")


def recall_at_k(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    _require(relevant)
    return len(_first_hits(ranked, relevant, k)) / len(relevant)


def hit_at_k(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    _require(relevant)
    return 1.0 if _first_hits(ranked, relevant, k) else 0.0


def reciprocal_rank(ranked: Sequence[str], relevant: set[str]) -> float:
    _require(relevant)
    hits = _first_hits(ranked, relevant, len(ranked))
    return 1.0 / hits[0] if hits else 0.0


def ndcg_at_k(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    _require(relevant)
    gain = sum(1 / math.log2(p + 1) for p in _first_hits(ranked, relevant, k))
    ideal = sum(1 / math.log2(i + 1) for i in range(1, min(len(relevant), k) + 1))
    return gain / ideal
