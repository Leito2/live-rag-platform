"""In-memory test double of ``ArticleStore`` (the real one is ``store_pg.PgStore``)."""
import threading

from rag_admin.service import Decide
from ragcore.domain.articles import Article
from ragcore.domain.contracts import KBChange


class InMemoryStore:
    def __init__(self):
        self.articles: dict[str, Article] = {}
        self.outbox: list[KBChange] = []
        self._lock = threading.Lock()

    def update(self, doc_id: str, decide: Decide) -> tuple[Article, KBChange | None]:
        with self._lock:
            article, change = decide(self.articles.get(doc_id))
            self.articles[doc_id] = article
            if change is not None:
                self.outbox.append(change)
            return article, change
