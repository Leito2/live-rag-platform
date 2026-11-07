"""Seam 4 (M4): SSE wire format and the heartbeat that keeps proxies from cutting an idle stream."""
import asyncio

import pytest

from rag_api.sse import HEARTBEAT, encode, with_heartbeat
from ragcore.domain.contracts import SSEEvent, StreamEvent

pytestmark = pytest.mark.anyio


def test_an_event_is_encoded_as_event_and_json_data_lines_ending_in_a_blank_line():
    wire = encode(StreamEvent(SSEEvent.TOKEN, {"text": "límite"}))

    assert wire == 'event: token\ndata: {"text": "límite"}\n\n'


def test_the_heartbeat_is_an_sse_comment_that_clients_ignore():
    assert HEARTBEAT.startswith(":") and HEARTBEAT.endswith("\n\n")


async def source(items, gap=0.0):
    for item in items:
        await asyncio.sleep(gap)
        yield item


async def test_items_pass_through_untouched_when_the_source_is_fast():
    out = [x async for x in with_heartbeat(source(["a", "b", "c"]), interval=1.0)]

    assert out == ["a", "b", "c"]


async def test_silence_longer_than_the_interval_yields_a_heartbeat_marker():
    out = [x async for x in with_heartbeat(source(["a"], gap=0.12), interval=0.03)]

    assert out[-1] == "a"
    assert out[0] is None and out.count(None) >= 2  # None = "send a heartbeat now"


async def test_closing_the_wrapper_closes_the_source():
    closed = asyncio.Event()

    async def endless():
        try:
            while True:
                yield "x"
                await asyncio.sleep(0.01)
        finally:
            closed.set()

    stream = with_heartbeat(endless(), interval=1.0)
    await anext(stream)
    await stream.aclose()

    assert closed.is_set()
