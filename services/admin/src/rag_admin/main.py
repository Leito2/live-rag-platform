"""Composition root of the Admin API: the only place that picks the Postgres adapter."""
import os

from rag_admin.api import create_app
from rag_admin.service import ArticleService
from rag_admin.store_pg import PgStore


def build_app():
    return create_app(ArticleService(PgStore(os.environ["DATABASE_URL"])))
