"""Outbox relay core (PLAN.md §3.2, ADR-1). Pure orchestration: no Postgres, no Kafka imports.

Order of operations is the whole guarantee: publish, wait for the broker, and only then mark rows as
sent. A crash in between re-publishes the rows (same ``event_id``), so delivery is at-least-once and
a change is never lost. Consumers drop duplicates by ``doc_version`` (ADR-3).
"""
import json
from dataclasses import dataclass
from typing import Protocol

TOPIC = "kb-changes"


class PublishError(RuntimeError):
    """The broker did not acknowledge every message of the batch."""


@dataclass(frozen=True)
class OutboxRow:
    id: int
    doc_id: str
    payload: dict


class OutboxSource(Protocol):
    def fetch_pending(self, limit: int) -> list[OutboxRow]:
        """Unsent rows ordered by ``id``."""
        ...

    def mark_sent(self, ids: list[int]) -> None: ...


class Publisher(Protocol):
    def publish(self, topic: str, key: bytes, value: bytes) -> None: ...

    def flush(self) -> None:
        """Block until every published message is acknowledged; raise ``PublishError`` otherwise."""
        ...


def relay_once(
    source: OutboxSource, publisher: Publisher, *, topic: str = TOPIC, batch_size: int = 100
) -> int:
    rows = source.fetch_pending(batch_size)
    if not rows:
        return 0
    for r in rows:
        value = json.dumps(r.payload, separators=(",", ":"), sort_keys=True).encode()
        publisher.publish(topic, r.doc_id.encode(), value)
    publisher.flush()
    source.mark_sent([r.id for r in rows])
    return len(rows)
