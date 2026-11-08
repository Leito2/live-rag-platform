"""CacheInvalidator over llm-gateway's ``POST /admin/cache/invalidate`` (ADR-0003).

Answers are cached by the gateway with ``X-Cache-Tags`` = the ``doc_id`` of every source they were built from.
After Spark has written the indexes, it asks the gateway to drop the answers that cite any changed document.
A failure raises, so the micro-batch is retried instead of leaving a stale answer behind.
"""
from collections.abc import Sequence

import httpx

MAX_TAGS_PER_REQUEST = 50  # the gateway rejects more


class GatewayCacheInvalidator:
    def __init__(self, base_url: str, api_key: str, *, client: httpx.Client | None = None):
        self._url = f"{base_url.rstrip('/')}/admin/cache/invalidate"
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._client = client or httpx.Client(timeout=httpx.Timeout(10.0))

    def invalidate(self, doc_ids: Sequence[str]) -> None:
        for start in range(0, len(doc_ids), MAX_TAGS_PER_REQUEST):
            tags = list(doc_ids[start:start + MAX_TAGS_PER_REQUEST])
            response = self._client.post(self._url, json={"tags": tags}, headers=self._headers)
            if response.status_code == 503 and self._code(response) == "cache_disabled":
                return  # the cache is off: no stale answer can exist
            if response.status_code >= 400:
                raise RuntimeError(f"cache invalidation failed: HTTP {response.status_code}")

    @staticmethod
    def _code(response: httpx.Response) -> str | None:
        try:
            return response.json()["error"]["code"]
        except (ValueError, KeyError, TypeError):
            return None
