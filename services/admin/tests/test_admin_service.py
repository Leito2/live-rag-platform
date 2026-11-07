"""Seam 2 (M1): the article service, against an in-memory store (PLAN.md §3.1, §4.3).

Atomicity of article + outbox in real Postgres is proved by the integration test (seam 6)."""
from datetime import UTC, datetime, timedelta

import pytest

from rag_admin.service import ArticleService
from rag_admin.testing import InMemoryStore
from ragcore.domain.articles import ArticleNotFound

T0 = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        self.now += timedelta(seconds=1)
        return self.now


@pytest.fixture
def env():
    store = InMemoryStore()
    return ArticleService(store, clock=Clock()), store


def put(service, body="Body"):
    return service.put("art_1", title="Fees", body_md=body, locale="es", product="cuenta")


def test_creating_an_article_writes_it_and_exactly_one_outbox_event(env):
    service, store = env

    result = put(service)

    assert (result.article.doc_version, result.changed) == (1, True)
    assert [e.event_id for e in store.outbox] == ["art_1#v1"]


def test_saving_the_same_content_twice_does_not_add_a_second_event(env):
    service, store = env
    put(service)

    result = put(service)

    assert (result.article.doc_version, result.changed) == (1, False)
    assert len(store.outbox) == 1


def test_edit_delete_restore_produces_strictly_increasing_versions(env):
    service, store = env

    put(service, "v1")
    put(service, "v2")
    service.delete("art_1")
    put(service, "v2")

    assert [(e.op, e.doc_version) for e in store.outbox] == [
        ("upsert", 1), ("upsert", 2), ("delete", 3), ("upsert", 4),
    ]


def test_deleting_an_unknown_article_raises(env):
    service, store = env

    with pytest.raises(ArticleNotFound):
        service.delete("nope")

    assert store.outbox == []


def test_deleting_twice_adds_one_delete_event(env):
    service, store = env
    put(service)

    first = service.delete("art_1")
    second = service.delete("art_1")

    assert (first.changed, second.changed) == (True, False)
    assert [e.op for e in store.outbox] == ["upsert", "delete"]
