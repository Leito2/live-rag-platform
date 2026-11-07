"""Article lifecycle rules shared by every writer of the knowledge base (PLAN.md §4.3, ADR-3).

Pure functions: given the current state and an operation, return the new state plus the event to
publish. ``doc_version`` only ever goes up, including delete and restore, so downstream consumers can
drop any event whose version is lower than the one already indexed.
"""
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal

from ragcore.domain.contracts import KBChange

Locale = Literal["es", "en"]


class ArticleNotFound(LookupError):
    """The article does not exist (never created)."""


@dataclass(frozen=True)
class Article:
    doc_id: str
    doc_version: int
    title: str
    body_md: str
    locale: Locale
    product: str | None
    deleted: bool
    updated_at: datetime


def _ns(moment: datetime) -> int:
    return int(moment.timestamp()) * 1_000_000_000 + moment.microsecond * 1_000


def put_article(
    current: Article | None,
    *,
    doc_id: str,
    title: str,
    body_md: str,
    locale: Locale,
    product: str | None,
    now: datetime,
) -> tuple[Article, KBChange | None]:
    """Create or edit an article. Saving identical content again emits no event."""
    if current is not None and not current.deleted and (
        (current.title, current.body_md, current.locale, current.product)
        == (title, body_md, locale, product)
    ):
        return current, None
    version = 1 if current is None else current.doc_version + 1
    article = Article(doc_id, version, title, body_md, locale, product, False, now)
    change = KBChange(
        event_id=f"{doc_id}#v{version}",
        op="upsert",
        doc_id=doc_id,
        doc_version=version,
        title=title,
        body_md=body_md,
        locale=locale,
        product=product,
        updated_at=now,
        ts_commit_ns=_ns(now),
    )
    return article, change


def delete_article(current: Article | None, *, now: datetime) -> tuple[Article, KBChange | None]:
    """Soft-delete. The row stays so a later restore continues the version sequence."""
    if current is None:
        raise ArticleNotFound
    if current.deleted:
        return current, None
    version = current.doc_version + 1
    article = replace(current, doc_version=version, deleted=True, updated_at=now)
    change = KBChange(
        event_id=f"{current.doc_id}#v{version}",
        op="delete",
        doc_id=current.doc_id,
        doc_version=version,
        locale=current.locale,
        product=current.product,
        updated_at=now,
        ts_commit_ns=_ns(now),
    )
    return article, change
