"""In-memory BM25 index: the lexical baseline that lets CI score retrieval with no service (PLAN.md §6.4).

It implements ``VectorIndex`` but ignores the vector and the ``mode``: it only ranks by BM25 over the same
tokens the sparse side of Qdrant uses. Real dense and hybrid numbers need the real stack
(``make eval-retrieval``).
"""
import math
from collections import Counter
from collections.abc import Sequence

from ragcore.domain.chunks import Chunk, EmbeddedChunk
from ragcore.domain.search import SearchHit, SearchQuery
from ragcore.domain.sparse import tokenize

K1, B = 1.2, 0.75


class LexicalMemoryIndex:
    def __init__(self) -> None:
        self._chunks: dict[str, tuple[Chunk, Counter[str], int]] = {}

    def upsert(self, chunks: Sequence[EmbeddedChunk]) -> None:
        for e in chunks:
            tokens = tokenize(e.chunk.text)
            self._chunks[e.chunk.point_id] = (e.chunk, Counter(tokens), len(tokens))

    def delete_doc(self, doc_id: str, from_chunk_index: int = 0) -> None:
        doomed = [
            pid
            for pid, (c, _, _) in self._chunks.items()
            if c.doc_id == doc_id and c.chunk_index >= from_chunk_index
        ]
        for pid in doomed:
            del self._chunks[pid]

    def count(self) -> int:
        return len(self._chunks)

    def search(self, query: SearchQuery) -> list[SearchHit]:
        pool = [
            (c, tf, n)
            for c, tf, n in self._chunks.values()
            if (query.locale is None or c.locale == query.locale)
            and (query.product is None or c.product == query.product)
        ]
        if not pool:
            return []
        avg_len = sum(n for _, _, n in pool) / len(pool)
        terms = set(tokenize(query.text))
        document_frequency = {t: sum(1 for _, tf, _ in pool if t in tf) for t in terms}
        scored = []
        for chunk, tf, length in pool:
            score = 0.0
            for term in terms:
                df = document_frequency[term]
                if not df or term not in tf:
                    continue
                idf = math.log(1 + (len(pool) - df + 0.5) / (df + 0.5))
                freq = tf[term]
                score += idf * freq * (K1 + 1) / (freq + K1 * (1 - B + B * length / avg_len))
            if score > 0:
                scored.append(SearchHit(chunk, score))
        scored.sort(key=lambda h: (-h.score, h.chunk.doc_id, h.chunk.chunk_index))
        return scored[: query.k]
