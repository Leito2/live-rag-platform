"""Seam 7 (M6): the cache invalidator calls llm-gateway's POST /admin/cache/invalidate (ADR-0003)."""
import json

import pytest

httpx = pytest.importorskip("httpx")

from ragcore.adapters.gateway_cache import GatewayCacheInvalidator  # noqa: E402


def invalidator_with(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return GatewayCacheInvalidator("http://gw/", "gw_key", client=client)


def test_it_posts_the_tags_with_the_client_key():
    seen = []

    def handler(request):
        seen.append((str(request.url), request.headers["authorization"], json.loads(request.content)))
        return httpx.Response(200, json={"removed": 2, "tags": ["a", "b"]})

    invalidator_with(handler).invalidate(["a", "b"])

    assert seen == [("http://gw/admin/cache/invalidate", "Bearer gw_key", {"tags": ["a", "b"]})]


def test_more_than_fifty_documents_are_sent_in_several_requests():
    sizes = []

    def handler(request):
        sizes.append(len(json.loads(request.content)["tags"]))
        return httpx.Response(200, json={"removed": 0, "tags": []})

    invalidator_with(handler).invalidate([f"doc-{i}" for i in range(120)])

    assert sizes == [50, 50, 20]


def test_nothing_is_sent_for_an_empty_batch():
    def handler(request):
        raise AssertionError("no request expected")

    invalidator_with(handler).invalidate([])


def test_a_disabled_cache_is_not_an_error():
    def handler(request):
        return httpx.Response(503, json={"error": {"code": "cache_disabled"}})

    invalidator_with(handler).invalidate(["a"])


def test_any_other_failure_raises_so_the_batch_is_retried():
    def handler(request):
        return httpx.Response(500, json={"error": {"code": "internal"}})

    with pytest.raises(RuntimeError, match="500"):
        invalidator_with(handler).invalidate(["a"])


def test_an_unreachable_gateway_raises_so_the_batch_is_retried():
    def handler(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(httpx.ConnectError):
        invalidator_with(handler).invalidate(["a"])
