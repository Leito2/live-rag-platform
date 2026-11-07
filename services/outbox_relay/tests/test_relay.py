"""Seam 4 (M1): the outbox relay, with a fake source and a fake publisher (PLAN.md §3.2, ADR-1).

Real Postgres + Redpanda behaviour (kill the relay, 0 lost events) is the integration test (seam 6)."""
import json

import pytest

from rag_outbox_relay.relay import OutboxRow, PublishError, relay_once


def row(i: int, doc_id: str = "art_1", version: int | None = None):
    version = version or i
    return OutboxRow(
        id=i,
        doc_id=doc_id,
        payload={
            "event_id": f"{doc_id}#v{version}",
            "op": "upsert",
            "doc_id": doc_id,
            "doc_version": version,
        },
    )


class FakeSource:
    def __init__(self, rows):
        self.rows = list(rows)
        self.sent: set[int] = set()
        self.fail_mark_once = False

    def fetch_pending(self, limit):
        return [r for r in sorted(self.rows, key=lambda r: r.id) if r.id not in self.sent][:limit]

    def mark_sent(self, ids):
        if self.fail_mark_once:
            self.fail_mark_once = False
            raise RuntimeError("crash between publish and mark_sent")
        self.sent.update(ids)


class FakePublisher:
    def __init__(self):
        self.messages: list[tuple[str, bytes, bytes]] = []
        self.fail = False

    def publish(self, topic, key, value):
        self.messages.append((topic, key, value))

    def flush(self):
        if self.fail:
            raise PublishError("broker down")


def test_publishes_pending_rows_in_order_keyed_by_doc_id():
    source = FakeSource([row(2, "b"), row(1, "a"), row(3, "a", version=2)])
    publisher = FakePublisher()

    count = relay_once(source, publisher)

    assert count == 3
    assert [(t, k) for t, k, _ in publisher.messages] == [
        ("kb-changes", b"a"),
        ("kb-changes", b"b"),
        ("kb-changes", b"a"),
    ]
    assert [json.loads(v)["event_id"] for _, _, v in publisher.messages] == ["a#v1", "b#v2", "a#v2"]
    assert source.sent == {1, 2, 3}


def test_nothing_pending_publishes_nothing():
    publisher = FakePublisher()

    assert relay_once(FakeSource([]), publisher) == 0
    assert publisher.messages == []


def test_rows_already_sent_are_not_published_again():
    source, publisher = FakeSource([row(1)]), FakePublisher()
    relay_once(source, publisher)

    assert relay_once(source, publisher) == 0
    assert len(publisher.messages) == 1


def test_broker_failure_marks_nothing_and_the_next_run_loses_nothing():
    source, publisher = FakeSource([row(1), row(2)]), FakePublisher()
    publisher.fail = True

    with pytest.raises(PublishError):
        relay_once(source, publisher)
    assert source.sent == set()

    publisher.fail = False
    publisher.messages.clear()
    assert relay_once(source, publisher) == 2
    assert [json.loads(v)["event_id"] for _, _, v in publisher.messages] == ["art_1#v1", "art_1#v2"]


def test_crash_before_mark_sent_republishes_the_same_events():
    """At-least-once: a duplicate with the same event_id is possible, a lost event is not."""
    source, publisher = FakeSource([row(1)]), FakePublisher()
    source.fail_mark_once = True

    with pytest.raises(RuntimeError):
        relay_once(source, publisher)
    relay_once(source, publisher)

    ids = [json.loads(v)["event_id"] for _, _, v in publisher.messages]
    assert ids == ["art_1#v1", "art_1#v1"]
    assert source.sent == {1}


def test_batch_size_limits_each_run():
    source, publisher = FakeSource([row(i) for i in range(1, 6)]), FakePublisher()

    assert [relay_once(source, publisher, batch_size=2) for _ in range(4)] == [2, 2, 1, 0]
