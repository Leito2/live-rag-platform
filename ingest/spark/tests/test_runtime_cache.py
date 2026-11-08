"""Seam 7 (M6): the ingest job invalidates the gateway cache only when a gateway is configured (ADR-0003)."""
import pytest

pytest.importorskip("qdrant_client")
pytest.importorskip("httpx")

from rag_ingest.runtime import build_invalidator  # noqa: E402
from ragcore.adapters.gateway_cache import GatewayCacheInvalidator  # noqa: E402


def test_without_a_gateway_there_is_no_invalidator():
    assert build_invalidator({}) is None
    assert build_invalidator({"GATEWAY_URL": "http://gw"}) is None  # a URL without a key is not enough


def test_the_cache_can_be_switched_off_explicitly():
    env = {"GATEWAY_URL": "http://gw", "GATEWAY_API_KEY": "k", "CACHE_INVALIDATION": "off"}
    assert build_invalidator(env) is None


def test_with_a_gateway_and_a_key_the_invalidator_is_the_gateway_adapter():
    env = {"GATEWAY_URL": "http://gw", "GATEWAY_API_KEY": "k"}
    assert isinstance(build_invalidator(env), GatewayCacheInvalidator)
