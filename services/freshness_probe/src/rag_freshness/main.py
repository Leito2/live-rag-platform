"""Composition root of the freshness probe: wires the Admin API, both indexes and the clock.

Continuous mode (default): one probe every ``--every`` seconds, each measurement stored in
``freshness_events``. Demo mode (``--n 20``): runs N probes and prints p50/p95 per index
(``make freshness-demo``).
"""
import argparse
import functools
import json
import os
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import httpx
import psycopg
from qdrant_client import QdrantClient

from rag_freshness.metrics import ProbeMetrics
from rag_freshness.probe import DOC_ID, Measurement, measure_once, percentile
from ragcore.adapters.onnx_embedder import OnnxEmbedder
from ragcore.adapters.pgvector_index import PgVectorIndex
from ragcore.adapters.prometheus import Registry, serve
from ragcore.adapters.qdrant_index import QdrantIndex
from ragcore.domain.search import SearchQuery

DEFAULTS = {
    "ADMIN_URL": "http://localhost:8000",
    "DATABASE_URL": "postgresql://rag:rag@localhost:5432/rag",
    "QDRANT_URL": "http://localhost:6333",
    "MODEL_DIR": "models/multilingual-e5-small",
}


class Probe:
    def __init__(self, env: dict[str, str] | None = None):
        cfg = {**DEFAULTS, **(env if env is not None else os.environ)}
        self._dsn, self._admin = cfg["DATABASE_URL"], cfg["ADMIN_URL"]
        model_dir = Path(cfg["MODEL_DIR"])
        embedder = OnnxEmbedder(model_dir / "model_qint8_avx512_vnni.onnx", model_dir / "tokenizer.json")
        self._embed = functools.lru_cache(maxsize=8)(embedder.embed_query)
        self._indexes = {
            "qdrant": QdrantIndex(QdrantClient(url=cfg["QDRANT_URL"]), "kb_live", 384),
            "pgvector": PgVectorIndex(self._dsn),
        }
        self.indexes = list(self._indexes)

    def _put(self, doc_id: str, body: str) -> int:
        payload = {"title": "Freshness probe", "body_md": body, "locale": "en", "product": "probe"}
        response = httpx.put(f"{self._admin}/articles/{doc_id}", json=payload, timeout=30)
        response.raise_for_status()
        return response.json()["doc_version"]

    def _searcher(self, name: str):
        def search(token: str) -> bool:
            query = SearchQuery(text=token, vector=self._embed(token), k=3, locale="en")
            return any(token in hit.chunk.text for hit in self._indexes[name].search(query))
        return search

    def once(self, timeout_s: float = 30.0, store: bool = True) -> list[Measurement]:
        found = measure_once(
            put=self._put, searchers={n: self._searcher(n) for n in self._indexes},
            now=lambda: datetime.now(UTC), sleep=time.sleep, timeout_s=timeout_s,
        )
        if store and found:
            with psycopg.connect(self._dsn) as conn, conn.cursor() as cur:
                cur.executemany(
                    """INSERT INTO freshness_events
                         (doc_id, doc_version, index_name, ts_commit, ts_retrievable)
                       VALUES (%s, %s, %s, %s, %s)""",
                    [(m.doc_id, m.doc_version, m.index_name, m.ts_commit, m.ts_retrievable) for m in found],
                )
        return found


def summarize(measurements: list[Measurement]) -> dict[str, dict[str, float]]:
    by_index: dict[str, list[float]] = defaultdict(list)
    for m in measurements:
        by_index[m.index_name].append(m.seconds)
    return {
        name: {"n": len(v), "p50_s": percentile(v, 50), "p95_s": percentile(v, 95), "max_s": max(v)}
        for name, v in by_index.items()
    }


def run_probes(probe: Probe, n: int, every_s: float) -> list[Measurement]:
    all_measurements: list[Measurement] = []
    for i in range(n):
        all_measurements += probe.once()
        if i < n - 1:
            time.sleep(every_s)
    return all_measurements


def main() -> None:
    parser = argparse.ArgumentParser(description="Freshness probe (PLAN.md §4.5)")
    parser.add_argument("--n", type=int, default=0, help="demo: run N probes and print the summary")
    parser.add_argument("--every", type=float, default=30.0, help="seconds between probes")
    parser.add_argument("--out", type=Path, help="write the summary as JSON")
    args = parser.parse_args()
    probe = Probe()
    if args.n:
        summary = summarize(run_probes(probe, args.n, args.every))
        print(json.dumps(summary, indent=2))
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return
    metrics = ProbeMetrics(Registry(), indexes=probe.indexes)
    serve(metrics.registry, int(os.environ.get("METRICS_PORT", "9109")))
    while True:
        found = probe.once()
        metrics.observe(found)
        for m in found:
            print(f"{m.index_name}: {m.seconds:.2f}s (doc {DOC_ID} v{m.doc_version})", flush=True)
        time.sleep(args.every)


if __name__ == "__main__":
    main()
