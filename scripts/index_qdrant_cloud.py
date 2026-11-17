"""Load the 340-article knowledge base into a Qdrant Cloud cluster (final test, plan B and Cloud Run).

    python scripts/index_qdrant_cloud.py     # QDRANT_URL and QDRANT_API_KEY: environment or .env.space

Same code path as the local stack (`process_batch`: chunk, embed, upsert under deterministic ids), but only
Qdrant is written, so no Postgres is needed. The alias `kb_live` is created like the ingest job does. The URL
and the key come from the environment and are never printed. Idempotent: running it twice changes nothing.
"""
import os
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from qdrant_client import QdrantClient

from kbgen.generator import generate_articles
from kbgen.sheet import load_sheet
from rag_ingest.runtime import DIM, LIVE_ALIAS, ensure_live_alias
from ragcore.adapters.onnx_embedder import OnnxEmbedder
from ragcore.adapters.qdrant_index import QdrantIndex
from ragcore.application.indexing import process_batch
from ragcore.domain.contracts import KBChange


class MemoryVersions:
    """Versions live only for this run: the cloud index has no Postgres next to it."""

    def __init__(self) -> None:
        self._seen: dict[str, int] = {}

    def get_many(self, doc_ids: Sequence[str]) -> dict[str, int]:
        return {d: self._seen[d] for d in doc_ids if d in self._seen}

    def set_many(self, versions: Mapping[str, int]) -> None:
        self._seen.update(versions)


def main() -> None:
    from envfile import load_env_file  # scripts/ is on sys.path when run as a script

    load_env_file()
    url, key = os.environ.get("QDRANT_URL"), os.environ.get("QDRANT_API_KEY")
    if not url or not key:
        sys.exit("set QDRANT_URL and QDRANT_API_KEY in the environment or .env.space (never printed)")
    model = Path(os.environ.get("MODEL_DIR", "models/multilingual-e5-small"))
    embedder = OnnxEmbedder(model / "model_qint8_avx512_vnni.onnx", model / "tokenizer.json")
    client = QdrantClient(url=url, api_key=key, timeout=120)
    ensure_live_alias(client)
    index = QdrantIndex(client, LIVE_ALIAS, DIM)
    now = datetime.now(UTC)
    events = [
        KBChange(event_id=f"{a.doc_id}#v1", op="upsert", doc_id=a.doc_id, doc_version=1, title=a.title,
                 body_md=a.body_md, locale=a.locale, product=a.product, updated_at=now, ts_commit_ns=1)
        for a in generate_articles(load_sheet("kb/product_sheet.yaml"))
    ]
    process_batch(events, embedder=embedder, indexes=[index], versions=MemoryVersions())
    print(f"{len(events)} articles indexed, {index.count()} chunks in the cluster")


if __name__ == "__main__":
    main()
