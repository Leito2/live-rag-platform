"""Seam 1 (M3): the retrieval use case (embed the question, search, optionally rerank), with fakes."""
from datetime import UTC, datetime

from ragcore.application.retrieval import retrieve
from ragcore.domain.chunks import Chunk
from ragcore.domain.search import SearchHit, SearchQuery

NOW = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)


def hit(doc_id, score=1.0):
    return SearchHit(Chunk(doc_id, 0, 1, "T", f"text of {doc_id}", "es", "p", NOW), score)


class FakeEmbedder:
    dim = 2

    def embed_query(self, text):
        return [float(len(text)), 1.0]


class FakeIndex:
    def __init__(self, hits):
        self.hits, self.queries = hits, []

    def search(self, query: SearchQuery):
        self.queries.append(query)
        return self.hits[: query.k]


class ReverseReranker:
    def __init__(self):
        self.seen = None

    def rerank(self, question, hits):
        self.seen = (question, [h.chunk.doc_id for h in hits])
        return list(reversed(hits))


def test_the_question_is_embedded_and_sent_to_the_index_with_its_filters():
    index = FakeIndex([hit("a")])

    retrieve("¿cuánto cuesta?", embedder=FakeEmbedder(), index=index, k=3, locale="es", product="cards")

    (query,) = index.queries
    assert (query.text, query.vector, query.k) == ("¿cuánto cuesta?", [15.0, 1.0], 3)
    assert (query.locale, query.product, query.mode) == ("es", "cards", "hybrid")


def test_without_a_reranker_the_index_order_is_kept():
    index = FakeIndex([hit("a"), hit("b"), hit("c")])

    hits = retrieve("q", embedder=FakeEmbedder(), index=index, k=2)

    assert [h.chunk.doc_id for h in hits] == ["a", "b"]


def test_a_reranker_sees_a_wider_candidate_list_and_decides_the_final_top_k():
    index = FakeIndex([hit(d) for d in "abcdef"])
    reranker = ReverseReranker()

    hits = retrieve("q", embedder=FakeEmbedder(), index=index, k=2, reranker=reranker, candidates=5)

    assert index.queries[0].k == 5
    assert reranker.seen == ("q", ["a", "b", "c", "d", "e"])
    assert [h.chunk.doc_id for h in hits] == ["e", "d"]


def test_candidates_never_go_below_k():
    index = FakeIndex([hit(d) for d in "abcdef"])

    retrieve("q", embedder=FakeEmbedder(), index=index, k=4, reranker=ReverseReranker(), candidates=2)

    assert index.queries[0].k == 4
