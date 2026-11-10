"""Composition root of the ingest job: the only place that picks adapters (ADR-0002).

Kept free of pyspark imports so it can be tested and reused by ``make reindex``.
"""
import os
from dataclasses import dataclass
from pathlib import Path

from qdrant_client import QdrantClient

from ragcore.adapters.gateway_cache import GatewayCacheInvalidator
from ragcore.adapters.onnx_embedder import OnnxEmbedder
from ragcore.adapters.pg_versions import PgVersionStore
from ragcore.adapters.pgvector_index import PgVectorIndex
from ragcore.adapters.qdrant_index import QdrantIndex

DIM = 384
LIVE_ALIAS = "kb_live"
FIRST_COLLECTION = "kb_v1"


@dataclass(frozen=True)
class Components:
    embedder: OnnxEmbedder
    indexes: list
    versions: PgVersionStore
    invalidator: GatewayCacheInvalidator | None = None


def ensure_live_alias(client: QdrantClient, alias: str = LIVE_ALIAS, first: str = FIRST_COLLECTION) -> None:
    """Writers and readers always use the alias, so re-indexing can swap collections with no downtime."""
    if alias in {a.alias_name for a in client.get_aliases().aliases}:
        return
    index = QdrantIndex(client, first, DIM)
    index.ensure_collection()
    index.swap_alias(alias, first)


def build_invalidator(env: dict[str, str]) -> GatewayCacheInvalidator | None:
    """The semantic cache lives in llm-gateway; without a URL and a key there is nothing to invalidate."""
    url, key = env.get("GATEWAY_URL"), env.get("GATEWAY_API_KEY")
    if not url or not key or env.get("CACHE_INVALIDATION", "on") == "off":
        return None
    return GatewayCacheInvalidator(url, key)


def build_components(env: dict[str, str] | None = None) -> Components:
    env = env if env is not None else dict(os.environ)
    model_dir = Path(env.get("MODEL_DIR", "models/multilingual-e5-small"))
    # the client default (5 s) is too short for a wait=true upsert of a batch on a loaded laptop
    client = QdrantClient(url=env["QDRANT_URL"], api_key=env.get("QDRANT_API_KEY") or None,
                          timeout=int(env.get("QDRANT_TIMEOUT_S", "30")))
    ensure_live_alias(client)
    dsn = env["DATABASE_URL"]
    return Components(
        embedder=OnnxEmbedder(model_dir / env.get("MODEL_FILE", "model_qint8_avx512_vnni.onnx"),
                              model_dir / "tokenizer.json", threads=int(env.get("ONNX_THREADS", "2"))),
        indexes=[QdrantIndex(client, LIVE_ALIAS, DIM), PgVectorIndex(dsn)],
        versions=PgVersionStore(dsn),
        invalidator=build_invalidator(env),
    )
