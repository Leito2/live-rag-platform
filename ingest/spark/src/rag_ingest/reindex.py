"""Blue/green re-index (PLAN.md §4.4): build ``kb_v{n+1}`` from ``articles``, then swap the ``kb_live`` alias.

Same code path as live ingestion (``process_batch``). Edits that arrive while the new collection is being
built keep flowing into the old one, so a catch-up pass re-indexes the articles changed since the start
right before the swap. pgvector has a single table, so it is rewritten in place (idempotent point ids).
"""
import os
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import UTC, datetime

import psycopg
from qdrant_client import QdrantClient

from rag_ingest.runtime import DIM, LIVE_ALIAS, Components, build_components, ensure_live_alias
from ragcore.adapters.qdrant_index import QdrantIndex
from ragcore.application.indexing import process_batch
from ragcore.domain.contracts import KBChange

_NAME = re.compile(r"^kb_v(\d+)$")
BATCH_DOCS = 50


def next_collection_name(names: Iterable[str]) -> str:
    versions = [int(m.group(1)) for n in names if (m := _NAME.match(n))]
    return f"kb_v{max(versions, default=0) + 1}"


class _ScratchVersions:
    """A re-index starts from nothing: no 'already indexed' versions to compare with."""

    def get_many(self, doc_ids: Sequence[str]) -> dict[str, int]:
        return {}

    def set_many(self, versions: Mapping[str, int]) -> None:
        pass


def _articles_as_events(dsn: str, since: datetime | None) -> Iterator[KBChange]:
    sql = (
        "SELECT doc_id, doc_version, title, body_md, locale, product, updated_at FROM articles "
        "WHERE NOT deleted AND (%s::timestamptz IS NULL OR updated_at >= %s) ORDER BY doc_id"
    )
    with psycopg.connect(dsn) as conn:
        for doc_id, version, title, body, locale, product, updated_at in conn.execute(sql, (since, since)):
            yield KBChange(event_id=f"{doc_id}#v{version}", op="upsert", doc_id=doc_id, doc_version=version,
                           title=title, body_md=body, locale=locale, product=product,
                           updated_at=updated_at, ts_commit_ns=0)


def _run(events: Iterable[KBChange], components: Components, new_index: QdrantIndex) -> int:
    batch, docs = [], 0
    indexes = [new_index, *components.indexes[1:]]
    for event in events:
        batch.append(event)
        if len(batch) == BATCH_DOCS:
            docs += process_batch(batch, embedder=components.embedder, indexes=indexes,
                                  versions=_ScratchVersions()).indexed_docs
            batch = []
    if batch:
        docs += process_batch(batch, embedder=components.embedder, indexes=indexes,
                              versions=_ScratchVersions()).indexed_docs
    return docs


def reindex(env: dict[str, str] | None = None, *, drop_old: bool = False) -> str:
    env = env if env is not None else dict(os.environ)
    components = build_components(env)
    client = QdrantClient(url=env["QDRANT_URL"], api_key=env.get("QDRANT_API_KEY") or None)
    dsn = env["DATABASE_URL"]
    ensure_live_alias(client)
    new_name = next_collection_name(c.name for c in client.get_collections().collections)
    new_index = QdrantIndex(client, new_name, DIM)
    new_index.ensure_collection()

    started = datetime.now(UTC)
    total = _run(_articles_as_events(dsn, None), components, new_index)
    total += _run(_articles_as_events(dsn, started), components, new_index)  # catch-up pass
    old = [a.collection_name for a in client.get_aliases().aliases if a.alias_name == LIVE_ALIAS]
    new_index.swap_alias(LIVE_ALIAS, new_name)
    if drop_old:
        for name in old:
            client.delete_collection(name)
    print(f"re-indexed {total} article passes into {new_name}; {LIVE_ALIAS} now points to it")
    return new_name


if __name__ == "__main__":
    reindex(drop_old=False)
