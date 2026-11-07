"""HTTP surface of the Admin API: a stand-in for the CMS (PLAN.md §3.1)."""
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Path
from pydantic import BaseModel, Field

from rag_admin.service import ArticleService, Result
from ragcore.domain.articles import ArticleNotFound

DocId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_.-]{1,64}$")]


class ArticleIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    body_md: str = Field(min_length=1, max_length=100_000)
    locale: Literal["es", "en"]
    product: str | None = None


class ChangeOut(BaseModel):
    doc_id: str
    doc_version: int
    changed: bool


def _out(result: Result) -> ChangeOut:
    article = result.article
    return ChangeOut(doc_id=article.doc_id, doc_version=article.doc_version, changed=result.changed)


def create_app(service: ArticleService) -> FastAPI:
    app = FastAPI(title="Admin API", version="0.1.0")

    @app.put("/articles/{doc_id}")
    def put_article(doc_id: DocId, body: ArticleIn) -> ChangeOut:
        return _out(service.put(doc_id, **body.model_dump()))

    @app.delete("/articles/{doc_id}")
    def delete_article(doc_id: DocId) -> ChangeOut:
        try:
            return _out(service.delete(doc_id))
        except ArticleNotFound:
            raise HTTPException(status_code=404, detail="article not found") from None

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
