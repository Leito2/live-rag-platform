"""SSE client for a deployed query API: lets the evaluation harness run against a URL (final test).

The API answers ``POST /ask`` with ``text/event-stream``; ``ask_remote`` turns it back into the same
``StreamEvent``s the in-process agent yields, so ``run_generation`` scores both the same way. A bearer token
(a private Hugging Face Space needs one) is only ever put in the request header.
"""
import json
from collections.abc import AsyncIterator, Iterable, Iterator

import httpx

from ragcore.domain.contracts import AskRequest, SSEEvent, StreamEvent


class _Block:
    """Accumulates the lines of one SSE block; ``feed`` returns an event when the blank line closes it."""

    def __init__(self) -> None:
        self.name: str | None = None
        self.data: list[str] = []

    def feed(self, line: str) -> StreamEvent | None:
        if line.startswith("event:"):
            self.name = line[6:].strip()
        elif line.startswith("data:"):
            self.data.append(line[5:].strip())
        elif line == "":
            name, data, self.name, self.data = self.name, self.data, None, []
            if name is not None:
                payload = json.loads("\n".join(data)) if data else {}
                return StreamEvent(SSEEvent(name), payload)
        return None  # comment lines (heartbeats) and fields of a block still open


def parse_sse(lines: Iterable[str]) -> Iterator[StreamEvent]:
    block = _Block()
    for line in lines:
        if (event := block.feed(line)) is not None:
            yield event


async def ask_remote(
    base_url: str, request: AskRequest, *, token: str | None = None, client: httpx.AsyncClient | None = None,
    timeout_s: float = 180.0,
) -> AsyncIterator[StreamEvent]:
    own = client is None
    client = client or httpx.AsyncClient(timeout=timeout_s)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        body = request.model_dump(exclude_none=True)
        url = f"{base_url.rstrip('/')}/ask"
        async with client.stream("POST", url, json=body, headers=headers) as response:
            if response.status_code != 200:
                yield StreamEvent(SSEEvent.ERROR, {"code": f"http_{response.status_code}"})
                return
            block = _Block()
            async for line in response.aiter_lines():
                if (event := block.feed(line)) is not None:
                    yield event
    except httpx.HTTPError as exc:
        yield StreamEvent(SSEEvent.ERROR, {"code": type(exc).__name__})
    finally:
        if own:
            await client.aclose()
