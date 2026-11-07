"""``make kb-seed``: generate the KB from the product sheet and PUT it through the Admin API.

Going through the API (not SQL) means every article also produces its outbox event, exactly like an edit.
"""
import argparse
from dataclasses import dataclass
from pathlib import Path

import httpx

from kbgen.generator import GeneratedArticle, generate_articles
from kbgen.sheet import load_sheet


@dataclass(frozen=True)
class SeedStats:
    created: int
    unchanged: int


def seed(
    articles: list[GeneratedArticle], base_url: str, *, transport: httpx.BaseTransport | None = None
) -> SeedStats:
    created = unchanged = 0
    with httpx.Client(base_url=base_url, transport=transport, timeout=30) as client:
        for a in articles:
            response = client.put(
                f"/articles/{a.doc_id}",
                json={"title": a.title, "body_md": a.body_md, "locale": a.locale, "product": a.product},
            )
            response.raise_for_status()
            if response.json()["changed"]:
                created += 1
            else:
                unchanged += 1
    return SeedStats(created, unchanged)


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed the knowledge base through the Admin API")
    parser.add_argument("--sheet", default="kb/product_sheet.yaml", type=Path)
    parser.add_argument("--url", default="http://localhost:8000")
    args = parser.parse_args()
    articles = generate_articles(load_sheet(args.sheet))
    stats = seed(articles, args.url)
    print(f"{len(articles)} articles: {stats.created} created/updated, {stats.unchanged} unchanged")


if __name__ == "__main__":
    main()
