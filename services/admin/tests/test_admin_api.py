"""Seam 3 (M1): HTTP contract of the Admin API (PLAN.md §3.1)."""
import pytest
from fastapi.testclient import TestClient

from rag_admin.api import create_app
from rag_admin.service import ArticleService
from rag_admin.testing import InMemoryStore

BODY = {"title": "Fees", "body_md": "# Fees\nTransfers cost 2%.", "locale": "en", "product": "transfers"}


@pytest.fixture
def client():
    return TestClient(create_app(ArticleService(InMemoryStore())))


def test_put_creates_an_article(client):
    r = client.put("/articles/art_1", json=BODY)

    assert r.status_code == 200
    assert r.json() == {"doc_id": "art_1", "doc_version": 1, "changed": True}


def test_repeating_the_same_put_is_idempotent(client):
    client.put("/articles/art_1", json=BODY)

    r = client.put("/articles/art_1", json=BODY)

    assert r.json() == {"doc_id": "art_1", "doc_version": 1, "changed": False}


def test_editing_returns_the_next_version(client):
    client.put("/articles/art_1", json=BODY)

    r = client.put("/articles/art_1", json={**BODY, "body_md": "changed"})

    assert r.json()["doc_version"] == 2


@pytest.mark.parametrize(
    "payload",
    [
        {**BODY, "locale": "fr"},
        {**BODY, "title": ""},
        {"title": "x", "locale": "es"},
    ],
)
def test_invalid_payloads_are_rejected(client, payload):
    assert client.put("/articles/art_1", json=payload).status_code == 422


def test_doc_id_with_unsafe_characters_is_rejected(client):
    assert client.put("/articles/a%20b", json=BODY).status_code == 422


def test_delete_bumps_the_version_and_a_second_delete_changes_nothing(client):
    client.put("/articles/art_1", json=BODY)

    first = client.delete("/articles/art_1")
    second = client.delete("/articles/art_1")

    assert first.json() == {"doc_id": "art_1", "doc_version": 2, "changed": True}
    assert second.json() == {"doc_id": "art_1", "doc_version": 2, "changed": False}


def test_delete_of_unknown_article_is_404(client):
    assert client.delete("/articles/ghost").status_code == 404


def test_put_after_delete_restores_with_a_higher_version(client):
    client.put("/articles/art_1", json=BODY)
    client.delete("/articles/art_1")

    r = client.put("/articles/art_1", json=BODY)

    assert r.json() == {"doc_id": "art_1", "doc_version": 3, "changed": True}
