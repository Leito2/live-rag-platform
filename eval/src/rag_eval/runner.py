"""Scores a search function against the questions' ground truth (PLAN.md §6.2)."""
import time
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from kbgen.questions import Question
from rag_eval.metrics import hit_at_k, ndcg_at_k, recall_at_k, reciprocal_rank
from ragcore.domain.search import SearchHit


def percentile(values: Sequence[float], pct: float) -> float:
    """Nearest-rank percentile."""
    ordered = sorted(values)
    rank = max(1, -(-len(ordered) * pct // 100))
    return ordered[int(rank) - 1]


def _means(rows: list[dict[str, float]]) -> dict[str, float]:
    return {name: sum(r[name] for r in rows) / len(rows) for name in rows[0]}


@dataclass(frozen=True)
class Report:
    n: int
    overall: dict[str, float]
    by_kind: dict[str, dict[str, float]]
    latency_ms: dict[str, float]

    def to_dict(self) -> dict:
        return {"n": self.n, "overall": self.overall, "by_kind": self.by_kind, "latency_ms": self.latency_ms}


def evaluate(
    questions: Sequence[Question],
    search: Callable[[Question], list[SearchHit]],
    *,
    k: int = 5,
    clock: Callable[[], float] = time.perf_counter,
) -> Report:
    rows: list[dict[str, float]] = []
    kinds: dict[str, list[dict[str, float]]] = defaultdict(list)
    latencies: list[float] = []
    for question in questions:
        start = clock()
        hits = search(question)
        latencies.append((clock() - start) * 1000)
        ranked = [h.chunk.doc_id for h in hits]
        relevant = set(question.relevant)
        row = {
            f"recall@{k}": recall_at_k(ranked, relevant, k),
            f"hit@{k}": hit_at_k(ranked, relevant, k),
            "mrr": reciprocal_rank(ranked, relevant),
            "ndcg@10": ndcg_at_k(ranked, relevant, 10),
        }
        rows.append(row)
        kinds[question.kind].append(row)
    return Report(
        n=len(rows),
        overall=_means(rows),
        by_kind={kind: _means(r) for kind, r in kinds.items()},
        latency_ms={"p50": percentile(latencies, 50), "p95": percentile(latencies, 95)},
    )
