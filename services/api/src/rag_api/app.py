"""HTTP surface of the query API: ``POST /ask`` streams SSE, ``GET /`` serves the minimal UI."""
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, Response, StreamingResponse

from rag_api.metrics import ApiMetrics
from rag_api.sse import HEARTBEAT, encode, with_heartbeat
from ragcore.adapters.prometheus import CONTENT_TYPE, Registry
from ragcore.domain.contracts import AskRequest, SSEEvent, StreamEvent

log = logging.getLogger("rag_api")
UI = Path(__file__).parent / "ui" / "index.html"
STREAM_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"}

Answer = Callable[[AskRequest], AsyncIterator[StreamEvent]]


def create_app(answer: Answer, *, heartbeat_s: float = 15.0, registry: Registry | None = None) -> FastAPI:
    app = FastAPI(title="Live RAG API")
    registry = registry or Registry()
    metrics = ApiMetrics(registry)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    @app.get("/metrics")
    def scrape() -> Response:
        return Response(registry.render(), media_type=CONTENT_TYPE)

    @app.get("/", response_class=HTMLResponse)
    def ui() -> str:
        return UI.read_text(encoding="utf-8")

    @app.post("/ask")
    async def ask(body: AskRequest) -> StreamingResponse:
        async def stream() -> AsyncIterator[str]:
            metrics.started()
            try:
                async with aclosing(with_heartbeat(answer(body), heartbeat_s)) as events:
                    async for item in events:
                        if item is not None:
                            metrics.observe(item)
                        yield HEARTBEAT if item is None else encode(item)
            except Exception:  # never leak internals to the client; the log has the stack
                log.exception("answer stream failed")
                error = StreamEvent(SSEEvent.ERROR, {"code": "internal_error"})
                metrics.observe(error)
                yield encode(error)
            finally:
                metrics.finished()

        return StreamingResponse(stream(), media_type="text/event-stream", headers=STREAM_HEADERS)

    return app
