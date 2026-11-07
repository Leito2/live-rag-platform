"""Seam 5b (M1): `make kb-seed` pushes every generated article through the Admin API (PLAN.md §3.1)."""
import json
from pathlib import Path

import httpx

from kbgen.generator import generate_articles
from kbgen.seed import seed
from kbgen.sheet import load_sheet

SHEET = Path(__file__).resolve().parents[1] / "product_sheet.yaml"


def test_seed_puts_each_article_once_with_its_fields():
    seen: list[tuple[str, str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, json.loads(request.content)))
        doc_id = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json={"doc_id": doc_id, "doc_version": 1, "changed": True})

    articles = generate_articles(load_sheet(SHEET))
    stats = seed(articles, "http://admin.test", transport=httpx.MockTransport(handler))

    assert stats.created == len(articles) and stats.unchanged == 0
    assert {m for m, _, _ in seen} == {"PUT"}
    assert len({p for _, p, _ in seen}) == len(articles)
    method, path, body = next(x for x in seen if x[1] == "/articles/transfers-overview-es")
    assert body["locale"] == "es" and body["product"] == "transfers" and body["title"]


def test_seeding_twice_reports_unchanged_articles():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"doc_id": "x", "doc_version": 1, "changed": False})

    articles = generate_articles(load_sheet(SHEET))[:5]
    stats = seed(articles, "http://admin.test", transport=httpx.MockTransport(handler))

    assert (stats.created, stats.unchanged) == (0, 5)
