"""Postgres ``ArticleStore``: article row + outbox row in ONE transaction (transactional outbox, ADR-1)."""
import psycopg
from psycopg.types.json import Jsonb

from rag_admin.service import Decide
from ragcore.domain.articles import Article
from ragcore.domain.contracts import KBChange

_SELECT = (
    "SELECT doc_id, doc_version, title, body_md, locale, product, deleted, updated_at "
    "FROM articles WHERE doc_id = %s"
)
_UPSERT = """
INSERT INTO articles (doc_id, doc_version, title, body_md, locale, product, deleted, updated_at)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (doc_id) DO UPDATE SET
  doc_version = EXCLUDED.doc_version, title = EXCLUDED.title, body_md = EXCLUDED.body_md,
  locale = EXCLUDED.locale, product = EXCLUDED.product, deleted = EXCLUDED.deleted,
  updated_at = EXCLUDED.updated_at
"""


class PgStore:
    def __init__(self, dsn: str):
        self._dsn = dsn

    def update(self, doc_id: str, decide: Decide) -> tuple[Article, KBChange | None]:
        # `with connect()` commits on success and rolls back on any exception.
        with psycopg.connect(self._dsn) as conn:
            # Serialises writers of the same document, also when the row does not exist yet.
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (doc_id,))
            row = conn.execute(_SELECT, (doc_id,)).fetchone()
            current = Article(*row) if row else None
            article, change = decide(current)
            if change is not None:
                conn.execute(
                    _UPSERT,
                    (article.doc_id, article.doc_version, article.title, article.body_md, article.locale,
                     article.product, article.deleted, article.updated_at),
                )
                conn.execute(
                    "INSERT INTO outbox (doc_id, payload) VALUES (%s, %s)",
                    (doc_id, Jsonb(change.model_dump(mode="json"))),
                )
                conn.execute("SELECT pg_notify('outbox', %s)", (doc_id,))
            return article, change
