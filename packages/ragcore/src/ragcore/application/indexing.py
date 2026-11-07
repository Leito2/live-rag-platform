"""Micro-batch indexing: the four cases of PLAN.md §4.1 as one pure use case (ADR-0002).

Spark's ``foreachBatch`` is a thin shell around :func:`process_batch`. Everything is idempotent
(deterministic point ids, versions recorded last), so a retried batch converges on the same state.
"""
from collections.abc import Sequence
from dataclasses import dataclass

from ragcore.domain.chunks import Chunk, EmbeddedChunk, chunk_markdown
from ragcore.domain.contracts import KBChange
from ragcore.ports import Embedder, VectorIndex, VersionStore


@dataclass(frozen=True)
class BatchResult:
    received: int
    indexed_docs: int
    deleted_docs: int
    stale: int
    chunks_written: int


def _latest_per_doc(events: Sequence[KBChange]) -> dict[str, KBChange]:
    latest: dict[str, KBChange] = {}
    for e in events:
        if e.doc_id not in latest or e.doc_version > latest[e.doc_id].doc_version:
            latest[e.doc_id] = e
    return latest


def _chunks_of(event: KBChange, max_chars: int) -> list[Chunk]:
    texts = chunk_markdown(event.title, event.body_md, max_chars)
    return [
        Chunk(event.doc_id, i, event.doc_version, event.title, text, event.locale, event.product,
              event.updated_at)
        for i, text in enumerate(texts)
    ]


def process_batch(
    events: Sequence[KBChange],
    *,
    embedder: Embedder,
    indexes: Sequence[VectorIndex],
    versions: VersionStore,
    max_chars: int = 1800,
    embed_batch: int = 64,
) -> BatchResult:
    latest = _latest_per_doc(events)  # 1. several edits in one batch => one indexing
    indexed = versions.get_many(list(latest))
    fresh = {d: e for d, e in latest.items() if e.doc_version > indexed.get(d, 0)}  # 2. drop old/replayed
    stale = len(latest) - len(fresh)

    deletes = [e for e in fresh.values() if e.op == "delete"]
    upserts = {e.doc_id: _chunks_of(e, max_chars) for e in fresh.values() if e.op == "upsert"}
    emptied = [d for d, chunks in upserts.items() if not chunks]  # an article with no text indexes nothing
    upserts = {d: chunks for d, chunks in upserts.items() if chunks}

    for index in indexes:  # 3. deletes
        for e in deletes:
            index.delete_doc(e.doc_id)
        for doc_id in emptied:
            index.delete_doc(doc_id)

    flat = [c for chunks in upserts.values() for c in chunks]  # 4. upserts, embeddings in batches
    vectors: list[list[float]] = []
    for start in range(0, len(flat), embed_batch):
        vectors.extend(embedder.embed_passages([c.text for c in flat[start:start + embed_batch]]))
    embedded = [EmbeddedChunk(c, v) for c, v in zip(flat, vectors, strict=True)]

    for index in indexes:
        if embedded:
            index.upsert(embedded)
        for doc_id, chunks in upserts.items():
            index.delete_doc(doc_id, from_chunk_index=len(chunks))  # leftovers of a shorter article

    # 5. versions last: if anything above failed, the replay redoes the (idempotent) work.
    versions.set_many({d: e.doc_version for d, e in fresh.items()})
    return BatchResult(len(events), len(upserts), len(deletes) + len(emptied), stale, len(embedded))
