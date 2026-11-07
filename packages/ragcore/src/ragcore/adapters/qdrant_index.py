"""Qdrant adapter: dense + sparse (BM25-style) vectors, fused server-side with RRF (PLAN.md §5.1, ADR-4)."""
from collections.abc import Sequence
from datetime import datetime

from qdrant_client import QdrantClient, models

from ragcore.domain.chunks import Chunk, EmbeddedChunk
from ragcore.domain.search import SearchHit, SearchQuery
from ragcore.domain.sparse import sparse_vector


def _payload(c: Chunk) -> dict:
    return {
        "doc_id": c.doc_id,
        "chunk_index": c.chunk_index,
        "doc_version": c.doc_version,
        "title": c.title,
        "text": c.text,
        "locale": c.locale,
        "product": c.product,
        "updated_at": c.updated_at.isoformat(),
    }


def _chunk(p: dict) -> Chunk:
    return Chunk(
        p["doc_id"], p["chunk_index"], p["doc_version"], p["title"], p["text"], p["locale"],
        p["product"], datetime.fromisoformat(p["updated_at"]),
    )


class QdrantIndex:
    """``collection`` may be a concrete collection or an alias (blue/green re-indexing, PLAN.md §4.4)."""

    def __init__(self, client: QdrantClient, collection: str, dim: int):
        self._client, self._collection, self._dim = client, collection, dim

    def ensure_collection(self) -> None:
        if self._client.collection_exists(self._collection):
            return
        self._client.create_collection(
            self._collection,
            vectors_config={"dense": models.VectorParams(size=self._dim, distance=models.Distance.COSINE)},
            sparse_vectors_config={"sparse": models.SparseVectorParams(modifier=models.Modifier.IDF)},
        )
        for field in ("doc_id", "locale", "product"):
            self._client.create_payload_index(self._collection, field, models.PayloadSchemaType.KEYWORD)
        self._client.create_payload_index(self._collection, "chunk_index", models.PayloadSchemaType.INTEGER)

    def upsert(self, chunks: Sequence[EmbeddedChunk]) -> None:
        points = []
        for e in chunks:
            idx, vals = sparse_vector(e.chunk.text)
            points.append(
                models.PointStruct(
                    id=e.chunk.point_id,
                    vector={"dense": e.vector, "sparse": models.SparseVector(indices=idx, values=vals)},
                    payload=_payload(e.chunk),
                )
            )
        if points:
            self._client.upsert(self._collection, points=points, wait=True)

    def delete_doc(self, doc_id: str, from_chunk_index: int = 0) -> None:
        must = [models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id))]
        if from_chunk_index:
            must.append(models.FieldCondition(key="chunk_index", range=models.Range(gte=from_chunk_index)))
        selector = models.FilterSelector(filter=models.Filter(must=must))
        self._client.delete(self._collection, points_selector=selector, wait=True)

    def search(self, query: SearchQuery) -> list[SearchHit]:
        must = []
        if query.locale:
            must.append(models.FieldCondition(key="locale", match=models.MatchValue(value=query.locale)))
        if query.product:
            must.append(models.FieldCondition(key="product", match=models.MatchValue(value=query.product)))
        flt = models.Filter(must=must) if must else None
        idx, vals = sparse_vector(query.text)
        limit = query.k * 4
        prefetch = []
        if query.mode in ("hybrid", "dense"):
            prefetch.append(models.Prefetch(query=query.vector, using="dense", filter=flt, limit=limit))
        if idx and query.mode in ("hybrid", "lexical"):
            sparse = models.SparseVector(indices=idx, values=vals)
            prefetch.append(models.Prefetch(query=sparse, using="sparse", filter=flt, limit=limit))
        if not prefetch:
            return []
        result = self._client.query_points(
            self._collection,
            prefetch=prefetch,
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            limit=query.k,
            with_payload=True,
        )
        return [SearchHit(_chunk(p.payload), p.score) for p in result.points]

    def count(self) -> int:
        return self._client.count(self._collection, exact=True).count

    def swap_alias(self, alias: str, new_collection: str) -> None:
        """Blue/green: point ``alias`` at ``new_collection`` atomically, with no downtime."""
        self._client.update_collection_aliases(
            [
                models.DeleteAliasOperation(delete_alias=models.DeleteAlias(alias_name=alias)),
                models.CreateAliasOperation(
                    create_alias=models.CreateAlias(collection_name=new_collection, alias_name=alias)
                ),
            ]
        )
