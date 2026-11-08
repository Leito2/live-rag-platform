"""Ports: what the application needs from the outside world (ADR-0002).

Signatures are v0 and will be refined by the first adapters (M2: ONNX embedder, Qdrant, pgvector).
A ChatModel port arrives with M4; the provider swap (mock/ollama/haiku) happens inside llm-gateway.
"""
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Protocol

from ragcore.domain.chat import ChatChunk, ChatMessage
from ragcore.domain.chunks import EmbeddedChunk
from ragcore.domain.search import SearchHit, SearchQuery


class Embedder(Protocol):
    """Same model at ingest and query time (ADR-5). e5 needs different prefixes for each side."""
    dim: int

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class VectorIndex(Protocol):
    """Implemented by Qdrant and pgvector with the same vectors, so they compare fairly (ADR-4)."""

    def upsert(self, chunks: Sequence[EmbeddedChunk]) -> None: ...

    def delete_doc(self, doc_id: str, from_chunk_index: int = 0) -> None:
        """Delete chunks with index ≥ from_chunk_index: 0 = whole doc, n = trailing cleanup (ADR-3)."""
        ...

    def search(self, query: SearchQuery) -> list[SearchHit]: ...


class ChatModel(Protocol):
    """Always reached through llm-gateway (ADR-6). Closing the iterator must cancel the upstream call."""

    def stream(
        self, messages: Sequence[ChatMessage], *, max_tokens: int | None = None, tags: Sequence[str] = ()
    ) -> AsyncIterator[ChatChunk]:
        """Raises ``ChatError`` if the call fails before or during the stream.

        ``tags`` are the documents the answer is built from: the gateway files a cached answer under them so
        it can drop it when one changes (ADR-0003).
        """
        ...


class Reranker(Protocol):
    """Reorders the candidates of a question (cross-encoder). Optional and off by default (PLAN §16)."""

    def rerank(self, question: str, hits: Sequence[SearchHit]) -> list[SearchHit]: ...


class VersionStore(Protocol):
    """Last indexed ``doc_version`` per document (table ``indexed_versions``, ADR-3)."""

    def get_many(self, doc_ids: Sequence[str]) -> dict[str, int]:
        """Versions for the ids that have one; unknown ids are absent from the result."""
        ...

    def set_many(self, versions: Mapping[str, int]) -> None: ...


class CacheInvalidator(Protocol):
    """Drops the cached answers that cite any of these documents (ADR-0003). Raises if it cannot."""

    def invalidate(self, doc_ids: Sequence[str]) -> None: ...
