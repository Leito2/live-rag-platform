"""Retrieval use case: embed the question, search, optionally rerank (PLAN.md §5.1)."""
from ragcore.domain.search import SearchHit, SearchQuery
from ragcore.ports import Embedder, Reranker, VectorIndex

DEFAULT_CANDIDATES = 20


def retrieve(
    question: str,
    *,
    embedder: Embedder,
    index: VectorIndex,
    k: int = 5,
    locale: str | None = None,
    product: str | None = None,
    reranker: Reranker | None = None,
    candidates: int = DEFAULT_CANDIDATES,
) -> list[SearchHit]:
    """The reranker is optional and off by default (PLAN §16): it sees ``candidates`` hits and keeps ``k``."""
    wanted = max(candidates, k) if reranker else k
    query = SearchQuery(text=question, vector=embedder.embed_query(question), k=wanted, locale=locale,
                        product=product)
    hits = index.search(query)
    if reranker is None:
        return hits[:k]
    return reranker.rerank(question, hits)[:k]
