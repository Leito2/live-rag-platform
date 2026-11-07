"""``VersionStore`` on Postgres: table ``indexed_versions`` (ADR-3). Versions never go backwards."""
from collections.abc import Mapping, Sequence

import psycopg

_SET = """
INSERT INTO indexed_versions (doc_id, doc_version) VALUES (%s, %s)
ON CONFLICT (doc_id) DO UPDATE
SET doc_version = GREATEST(indexed_versions.doc_version, EXCLUDED.doc_version)
"""


class PgVersionStore:
    def __init__(self, dsn: str):
        self._dsn = dsn

    def get_many(self, doc_ids: Sequence[str]) -> dict[str, int]:
        if not doc_ids:
            return {}
        with psycopg.connect(self._dsn) as conn:
            rows = conn.execute(
                "SELECT doc_id, doc_version FROM indexed_versions WHERE doc_id = ANY(%s)", (list(doc_ids),)
            ).fetchall()
        return dict(rows)

    def set_many(self, versions: Mapping[str, int]) -> None:
        if not versions:
            return
        with psycopg.connect(self._dsn) as conn, conn.cursor() as cur:
            cur.executemany(_SET, list(versions.items()))
