"""Seam 3 (M4): the llm-gateway chat adapter speaks OpenAI-compatible SSE (ADR-6). httpx mock transport."""
import json

import pytest

httpx = pytest.importorskip("httpx")

from ragcore.adapters.gateway_chat import GatewayChatModel  # noqa: E402
from ragcore.domain.chat import ChatChunk, ChatError, ChatMessage  # noqa: E402

pytestmark = pytest.mark.anyio

MESSAGES = [ChatMessage("system", "be brief"), ChatMessage("user", "hi")]


def sse(*events):
    """Server-sent events as raw bytes; a string is sent as it is, a dict as a JSON `data:` line."""
    return b"".join(
        (e if isinstance(e, str) else f"data: {json.dumps(e)}\n\n").encode() for e in events
    )


def delta(text):
    return {"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]}


USAGE = {"model": "mock-fast", "choices": [],
         "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15}}


class Body(httpx.AsyncByteStream):
    def __init__(self, parts):
        self.parts, self.closed = parts, False

    async def __aiter__(self):
        for part in self.parts:
            yield part

    async def aclose(self):
        self.closed = True


def model_with(handler, **kw):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return GatewayChatModel("http://gw", "gw_key", "fast", client=client, **kw)


async def collect(model, **kw):
    return [chunk async for chunk in model.stream(MESSAGES, **kw)]


async def test_text_deltas_and_the_final_usage_are_yielded_in_order():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers["authorization"]
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        events = sse(delta("Hola"), delta(" mundo"), USAGE, "data: [DONE]\n\n")
        return httpx.Response(200, stream=Body([events]))

    chunks = await collect(model_with(handler), max_tokens=50)

    assert [c.text for c in chunks] == ["Hola", " mundo", ""]
    assert chunks[-1] == ChatChunk(prompt_tokens=12, completion_tokens=3, model="mock-fast")
    assert seen["auth"] == "Bearer gw_key" and seen["url"] == "http://gw/v1/chat/completions"
    assert seen["body"]["model"] == "fast" and seen["body"]["stream"] is True
    assert seen["body"]["stream_options"] == {"include_usage": True} and seen["body"]["max_tokens"] == 50
    assert seen["body"]["messages"] == [{"role": "system", "content": "be brief"},
                                        {"role": "user", "content": "hi"}]


async def test_keep_alive_comments_and_blank_lines_are_ignored():
    def handler(request):
        events = sse(": ping\n\n", delta("ok"), ": ping\n\n", "data: [DONE]\n\n")
        return httpx.Response(200, stream=Body([events]))

    assert [c.text for c in await collect(model_with(handler))] == ["ok"]


@pytest.mark.parametrize(
    "status,code", [(429, "rate_limited"), (402, "budget_exceeded"), (503, "no_provider")]
)
async def test_http_errors_become_chat_errors_with_the_gateways_code(status, code):
    def handler(request):
        return httpx.Response(status, json={"error": {"message": "nope", "type": "x", "code": code}})

    with pytest.raises(ChatError) as caught:
        await collect(model_with(handler))

    assert caught.value.code == code


async def test_an_error_event_in_the_middle_of_the_stream_is_raised():
    def handler(request):
        error = {"error": {"message": "upstream died", "type": "server_error", "code": "upstream_failed"}}
        return httpx.Response(200, stream=Body([sse(delta("partial"), error)]))

    chunks = []
    with pytest.raises(ChatError) as caught:
        async for chunk in model_with(handler).stream(MESSAGES):
            chunks.append(chunk.text)

    assert chunks == ["partial"] and caught.value.code == "upstream_failed"


async def test_an_unreachable_gateway_is_a_chat_error():
    def handler(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(ChatError) as caught:
        await collect(model_with(handler))

    assert caught.value.code == "gateway_unreachable"


async def test_closing_the_stream_early_closes_the_http_response():
    body = Body([sse(delta("a"), delta("b"), delta("c"))])

    stream = model_with(lambda request: httpx.Response(200, stream=body)).stream(MESSAGES)
    first = await anext(stream)
    await stream.aclose()

    assert first.text == "a" and body.closed


async def test_cache_tags_travel_in_the_x_cache_tags_header_and_only_when_given():
    seen = []

    def handler(request):
        seen.append(request.headers.get("x-cache-tags"))
        return httpx.Response(200, stream=Body([sse(delta("ok"), "data: [DONE]\n\n")]))

    model = model_with(handler)
    await collect(model, tags=["transfers-daily_limit-es", "cards-fee-es"])
    await collect(model)

    assert seen == ["transfers-daily_limit-es,cards-fee-es", None]
