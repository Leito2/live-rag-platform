"""HTTP surface of the query API: ``POST /ask`` streams SSE, ``GET /`` serves the minimal UI."""
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, StreamingResponse

from rag_api.sse import HEARTBEAT, encode, with_heartbeat
from ragcore.domain.contracts import AskRequest, SSEEvent, StreamEvent

log = logging.getLogger("rag_api")
UI = Path(__file__).parent / "ui" / "index.html"
STREAM_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"}

Answer = Callable[[AskRequest], AsyncIterator[StreamEvent]]


def create_app(answer: Answer, *, heartbeat_s: float = 15.0) -> FastAPI:
    app = FastAPI(title="Live RAG API")

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse)
    def ui() -> str:
        return UI.read_text(encoding="utf-8")

    @app.post("/ask")
    async def ask(body: AskRequest) -> StreamingResponse:
        async def stream() -> AsyncIterator[str]:
            try:
                async with aclosing(with_heartbeat(answer(body), heartbeat_s)) as events:
                    async for item in events:
                        yield HEARTBEAT if item is None else encode(item)
            except Exception:  # never leak internals to the client; the log has the stack
                log.exception("answer stream failed")
                yield encode(StreamEvent(SSEEvent.ERROR, {"code": "internal_error"}))

        return StreamingResponse(stream(), media_type="text/event-stream", headers=STREAM_HEADERS)

    return app
