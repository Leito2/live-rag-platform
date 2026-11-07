"""Server-sent events: wire format and heartbeat (PLAN.md §5.4)."""
import asyncio
import json
from collections.abc import AsyncIterator

from ragcore.domain.contracts import StreamEvent

# An SSE comment: clients ignore it, proxies and Cloud Run see traffic and keep the connection open.
HEARTBEAT = ": keep-alive\n\n"


def encode(event: StreamEvent) -> str:
    return f"event: {event.name.value}\ndata: {json.dumps(event.data, ensure_ascii=False)}\n\n"


async def with_heartbeat[T](source: AsyncIterator[T], interval: float) -> AsyncIterator[T | None]:
    """Pass items through; yield ``None`` whenever ``interval`` seconds pass without one.

    Closing this generator (client left) closes ``source`` too, so its ``finally`` blocks run and the model
    call upstream is cancelled.
    """
    iterator = aiter(source)
    pending = asyncio.ensure_future(anext(iterator))
    try:
        while True:
            done, _ = await asyncio.wait({pending}, timeout=interval)
            if not done:
                yield None
                continue
            try:
                item = pending.result()
            except StopAsyncIteration:
                return
            yield item
            pending = asyncio.ensure_future(anext(iterator))
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        close = getattr(source, "aclose", None)
        if close:
            await close()
