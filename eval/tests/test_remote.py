"""The SSE client used to run the question set against a deployed API (Hugging Face Space or Cloud Run)."""
import httpx
import pytest

from rag_eval.remote import ask_remote, parse_sse
from ragcore.domain.contracts import AskRequest, SSEEvent

BODY = (
    "event: status\ndata: {\"step\": \"retrieve\"}\n\n"
    ": keep-alive\n\n"
    "event: token\ndata: {\"text\": \"Hola \u00e1\"}\n\n"
    "event: done\ndata: {\"abstained\": false}\n\n"
)


def test_parse_sse_yields_named_events_and_skips_comments():
    events = list(parse_sse(BODY.splitlines()))

    assert [(e.name, e.data) for e in events] == [
        (SSEEvent.STATUS, {"step": "retrieve"}),
        (SSEEvent.TOKEN, {"text": "Hola á"}),
        (SSEEvent.DONE, {"abstained": False}),
    ]


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_ask_remote_posts_the_question_and_sends_the_token_without_exposing_it(anyio_backend):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        seen["url"] = str(request.url)
        return httpx.Response(200, text=BODY, headers={"content-type": "text/event-stream"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    events = [e async for e in ask_remote("https://space.example", AskRequest(question="hola?"),
                                          token="hf_secret", client=client)]

    assert [e.name for e in events][-1] == SSEEvent.DONE and seen["url"] == "https://space.example/ask"
    assert seen["auth"] == "Bearer hf_secret"


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_a_failed_http_status_becomes_an_error_event(anyio_backend):
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(503)))

    request = AskRequest(question="hola?")
    events = [e async for e in ask_remote("https://space.example", request, client=client)]

    assert [(e.name, e.data["code"]) for e in events] == [(SSEEvent.ERROR, "http_503")]
