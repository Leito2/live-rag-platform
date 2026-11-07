"""pgvector adapter: HNSW dense search + ``tsvector`` lexical search, fused with RRF (PLAN.md §5.1, ADR-4).

Both searches run in SQL; the fusion is plain Python so it matches Qdrant's server-side RRF (k = 60).
"""
import threading
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime

import psycopg

from ragcore.domain.chunks import Chunk, EmbeddedChunk
from ragcore.domain.search import SearchHit, SearchQuery

RRF_K = 60
_COLUMNS = "doc_id, chunk_index, doc_version, text, locale, point_id"

_UPSERT = """
INSERT INTO kb_chunks (point_id, doc_id, chunk_index, doc_version, locale, text, embedding)
VALUES (%s, %s, %s, %s, %s, %s, %s::vector)
ON CONFLICT (point_id) DO UPDATE SET doc_version = EXCLUDED.doc_version, locale = EXCLUDED.locale,
  text = EXCLUDED.text, embedding = EXCLUDED.embedding
"""

# A question rarely contains every word of the chunk it needs, so the terms are OR-ed (like BM25 and
# Qdrant's sparse side); `websearch_to_tsquery` would AND them and miss almost everything.
_LEXICAL = """
SELECT {columns} FROM kb_chunks,
  LATERAL (SELECT replace(plainto_tsquery(
    CASE locale WHEN 'es' THEN 'spanish'::regconfig ELSE 'english'::regconfig END, %s)::text,
    ' & ', ' | ')::tsquery AS query) q
WHERE tsv @@ q.query {locale_filter}
ORDER BY ts_rank(tsv, q.query) DESC LIMIT %s
"""


def _vec(values: Sequence[float]) -> str:
    return "[" + ",".join(repr(float(v)) for v in values) + "]"


class PgVectorIndex:
    def __init__(self, dsn: str):
        self._dsn = dsn
        self._reader = threading.local()

    def _read_connection(self) -> psycopg.Connection:
        """One read connection per thread: opening one per search costs more than the search itself."""
        conn = getattr(self._reader, "conn", None)
        if conn is None or conn.closed or conn.broken:
            conn = psycopg.connect(self._dsn, autocommit=True)
            self._reader.conn = conn
        return conn

    def upsert(self, chunks: Sequence[EmbeddedChunk]) -> None:
        rows = [
            (e.chunk.point_id, e.chunk.doc_id, e.chunk.chunk_index, e.chunk.doc_version, e.chunk.locale,
             e.chunk.text, _vec(e.vector))
            for e in chunks
        ]
        if not rows:
            return
        with psycopg.connect(self._dsn) as conn, conn.cursor() as cur:
            cur.executemany(_UPSERT, rows)

    def delete_doc(self, doc_id: str, from_chunk_index: int = 0) -> None:
        with psycopg.connect(self._dsn) as conn:
            conn.execute(
                "DELETE FROM kb_chunks WHERE doc_id = %s AND chunk_index >= %s", (doc_id, from_chunk_index)
            )

    def search(self, query: SearchQuery) -> list[SearchHit]:
        limit = query.k * 4
        locale_args = [query.locale] if query.locale else []
        where = "WHERE locale = %s" if query.locale else ""
        lexical_sql = _LEXICAL.format(
            columns=_COLUMNS, locale_filter="AND locale = %s" if query.locale else ""
        )
        dense, lexical = [], []
        conn = self._read_connection()
        if query.mode in ("hybrid", "dense"):
            dense = conn.execute(
                f"SELECT {_COLUMNS} FROM kb_chunks {where} ORDER BY embedding <=> %s::vector LIMIT %s",
                [*locale_args, _vec(query.vector), limit],
            ).fetchall()
        if query.mode in ("hybrid", "lexical"):
            lexical = conn.execute(lexical_sql, [query.text, *locale_args, limit]).fetchall()
        scores: dict[str, float] = defaultdict(float)
        rows: dict[str, tuple] = {}
        for ranking in (dense, lexical):
            for rank, row in enumerate(ranking, start=1):
                scores[row[5]] += 1.0 / (RRF_K + rank)
                rows[row[5]] = row
        best = sorted(scores, key=scores.__getitem__, reverse=True)[: query.k]
        return [SearchHit(_chunk(rows[pid]), scores[pid]) for pid in best]

    def count(self) -> int:
        with psycopg.connect(self._dsn) as conn:
            return conn.execute("SELECT count(*) FROM kb_chunks").fetchone()[0]


def _chunk(row: tuple) -> Chunk:
    doc_id, chunk_index, doc_version, text, locale, _ = row
    # title, product and updated_at are not stored in kb_chunks (PLAN §2.3): the API joins `articles`.
    return Chunk(doc_id, chunk_index, doc_version, "", text, locale, None, datetime.fromtimestamp(0, UTC))
