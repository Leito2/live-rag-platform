"""ChatModel over llm-gateway's OpenAI-compatible endpoint (PLAN.md §3.8, ADR-6).

The API never calls a provider directly: it asks the gateway for an *alias* (``fast``, ``smart``) and the
gateway picks the provider (mock, Ollama, a free tier), with cache, breaker and budget in front.
"""
import json
from collections.abc import AsyncIterator, Sequence
from contextlib import aclosing

import httpx

from ragcore.domain.chat import ChatChunk, ChatError, ChatMessage

_TIMEOUT = httpx.Timeout(connect=5.0, read=60.0, write=10.0, pool=5.0)


def _error_code(payload: object, fallback: str) -> str:
    error = payload.get("error") if isinstance(payload, dict) else None
    return str(error.get("code") or error.get("type") or fallback) if isinstance(error, dict) else fallback


class GatewayChatModel:
    def __init__(self, base_url: str, api_key: str, alias: str, *, client: httpx.AsyncClient | None = None):
        self._url = f"{base_url.rstrip('/')}/v1/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._alias = alias
        self._client = client or httpx.AsyncClient(timeout=_TIMEOUT)

    async def stream(
        self, messages: Sequence[ChatMessage], *, max_tokens: int | None = None, tags: Sequence[str] = ()
    ) -> AsyncIterator[ChatChunk]:
        body = {
            "model": self._alias,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        headers = {**self._headers, "X-Cache-Tags": ",".join(tags)} if tags else self._headers
        try:
            async with self._client.stream("POST", self._url, json=body, headers=headers) as response:
                if response.status_code >= 400:
                    await response.aread()
                    try:
                        payload = response.json()
                    except ValueError:
                        payload = None
                    raise ChatError(_error_code(payload, f"http_{response.status_code}"))
                async with aclosing(response.aiter_lines()) as lines:
                    async for line in lines:
                        chunk = self._parse(line)
                        if chunk is _DONE:
                            return
                        if chunk is not None:
                            yield chunk
        except httpx.TransportError as error:
            raise ChatError("gateway_unreachable", str(error)) from error

    @staticmethod
    def _parse(line: str) -> "ChatChunk | object | None":
        if not line.startswith("data:"):
            return None  # blank separator or `: ping` keep-alive comment
        data = line[5:].strip()
        if data == "[DONE]":
            return _DONE
        payload = json.loads(data)
        if "error" in payload:
            raise ChatError(_error_code(payload, "upstream_error"))
        usage = payload.get("usage")
        choices = payload.get("choices") or []
        text = (choices[0].get("delta") or {}).get("content") or "" if choices else ""
        if usage and not text:
            return ChatChunk(prompt_tokens=usage.get("prompt_tokens"),
                             completion_tokens=usage.get("completion_tokens"), model=payload.get("model"))
        return ChatChunk(text=text) if text else None

    async def aclose(self) -> None:
        await self._client.aclose()


_DONE = object()
