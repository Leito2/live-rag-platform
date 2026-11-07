"""Article use cases for the Admin API (PLAN.md §3.1). Rules live in ``ragcore.domain.articles``."""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from ragcore.domain.articles import Article, Locale, delete_article, put_article
from ragcore.domain.contracts import KBChange

Decide = Callable[[Article | None], tuple[Article, KBChange | None]]


class ArticleStore(Protocol):
    def update(self, doc_id: str, decide: Decide) -> tuple[Article, KBChange | None]:
        """Run ``decide`` on the current state and persist article + outbox event atomically.

        Concurrent updates of the same ``doc_id`` are serialised. Nothing is written if ``decide`` raises.
        """
        ...


@dataclass(frozen=True)
class Result:
    article: Article
    changed: bool


def _utcnow() -> datetime:
    return datetime.now(UTC)


class ArticleService:
    def __init__(self, store: ArticleStore, clock: Callable[[], datetime] = _utcnow):
        self._store = store
        self._clock = clock

    def put(self, doc_id: str, *, title: str, body_md: str, locale: Locale, product: str | None) -> Result:
        now = self._clock()
        article, change = self._store.update(
            doc_id,
            lambda current: put_article(
                current, doc_id=doc_id, title=title, body_md=body_md, locale=locale, product=product, now=now
            ),
        )
        return Result(article, change is not None)

    def delete(self, doc_id: str) -> Result:
        now = self._clock()
        article, change = self._store.update(doc_id, lambda current: delete_article(current, now=now))
        return Result(article, change is not None)
