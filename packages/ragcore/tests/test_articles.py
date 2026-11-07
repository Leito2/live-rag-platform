"""Seam 1 (M1): version rules of the article lifecycle, pure domain (PLAN.md §4.3, ADR-3)."""
import random
from datetime import UTC, datetime, timedelta

import pytest

from ragcore.domain.articles import Article, ArticleNotFound, delete_article, put_article

T0 = datetime(2026, 11, 7, 12, 0, 0, 123456, tzinfo=UTC)


def put(current, body="Body", title="Fees", at=T0, doc_id="art_1"):
    return put_article(
        current, doc_id=doc_id, title=title, body_md=body, locale="es", product="cuenta", now=at
    )


def test_first_put_creates_version_1_and_one_upsert_event():
    article, change = put(None)

    assert article.doc_version == 1
    assert change is not None
    assert (change.op, change.doc_id, change.doc_version) == ("upsert", "art_1", 1)
    assert change.event_id == "art_1#v1"
    assert change.body_md == "Body"
    assert change.ts_commit_ns == 1_794_052_800_123_456_000


def test_editing_content_bumps_version_by_one():
    first, _ = put(None)
    second, change = put(first, body="New body", at=T0 + timedelta(seconds=5))

    assert second.doc_version == 2
    assert change is not None and change.doc_version == 2
    assert change.event_id == "art_1#v2"


def test_putting_identical_content_again_emits_nothing():
    first, _ = put(None)
    again, change = put(first, at=T0 + timedelta(seconds=5))

    assert change is None
    assert again == first


def test_delete_emits_a_delete_event_and_still_bumps_the_version():
    first, _ = put(None)
    deleted, change = delete_article(first, now=T0 + timedelta(seconds=1))

    assert deleted.deleted is True
    assert deleted.doc_version == 2
    assert change is not None
    assert (change.op, change.doc_version) == ("delete", 2)
    assert change.body_md == ""


def test_restoring_a_deleted_article_never_reuses_an_older_version():
    first, _ = put(None)
    deleted, _ = delete_article(first, now=T0 + timedelta(seconds=1))
    restored, change = put(deleted, at=T0 + timedelta(seconds=2))

    assert restored.deleted is False
    assert restored.doc_version == 3
    assert change is not None and (change.op, change.doc_version) == ("upsert", 3)


def test_deleting_twice_is_a_noop():
    first, _ = put(None)
    deleted, _ = delete_article(first, now=T0)
    again, change = delete_article(deleted, now=T0 + timedelta(seconds=1))

    assert change is None
    assert again == deleted


def test_deleting_a_missing_article_raises():
    with pytest.raises(ArticleNotFound):
        delete_article(None, now=T0)


def test_emitted_versions_increase_by_exactly_one_over_any_sequence_of_operations():
    rng = random.Random(7)
    current: Article | None = None
    emitted: list[int] = []
    for step in range(300):
        at = T0 + timedelta(seconds=step)
        if current is not None and rng.random() < 0.35:
            current, change = delete_article(current, now=at)
        else:
            current, change = put(current, body=f"body-{rng.randint(0, 3)}", at=at)
        if change is not None:
            emitted.append(change.doc_version)

    assert emitted == list(range(1, len(emitted) + 1))
