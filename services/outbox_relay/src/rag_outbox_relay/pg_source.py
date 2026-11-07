"""Postgres side of the relay: reads and marks ``outbox`` rows."""
import psycopg

from rag_outbox_relay.relay import OutboxRow


class PgOutbox:
    def __init__(self, dsn: str):
        self._dsn = dsn

    def fetch_pending(self, limit: int) -> list[OutboxRow]:
        with psycopg.connect(self._dsn) as conn:
            rows = conn.execute(
                "SELECT id, doc_id, payload FROM outbox WHERE sent_at IS NULL ORDER BY id LIMIT %s", (limit,)
            ).fetchall()
        return [OutboxRow(id=r[0], doc_id=r[1], payload=r[2]) for r in rows]

    def mark_sent(self, ids: list[int]) -> None:
        with psycopg.connect(self._dsn) as conn:
            conn.execute("UPDATE outbox SET sent_at = now() WHERE id = ANY(%s)", (ids,))

    def purge_sent(self, older_than_hours: int = 24) -> int:
        with psycopg.connect(self._dsn) as conn:
            cur = conn.execute(
                "DELETE FROM outbox "
                "WHERE sent_at IS NOT NULL AND sent_at < now() - make_interval(hours => %s)",
                (older_than_hours,),
            )
            return cur.rowcount
