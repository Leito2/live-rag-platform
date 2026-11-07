"""Qdrant vs pgvector, on the same chunks and the same vectors (PLAN.md §5.1, ADR-4, M3 acceptance).

Indexes the generated KB into both stores with the real indexing use case and the real e5 model, then scores
dense, lexical and hybrid search on each. Query embeddings are computed once, outside the timed region, so
latency is the store's search time (the embedding cost is reported on its own).

``python -m rag_eval.compare --out docs/results/m3/retrieval.json``  (needs Postgres + Qdrant; see Makefile)
"""
import argparse
import json
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from qdrant_client import QdrantClient

from kbgen.generator import generate_articles
from kbgen.questions import Question, generate_questions
from kbgen.sheet import load_sheet
from rag_eval.gate import SHEET_PATH
from rag_eval.runner import Report, evaluate, percentile
from ragcore.adapters.onnx_embedder import OnnxEmbedder
from ragcore.adapters.pgvector_index import PgVectorIndex
from ragcore.adapters.qdrant_index import QdrantIndex
from ragcore.application.indexing import process_batch
from ragcore.domain.contracts import KBChange
from ragcore.domain.search import SearchQuery
from ragcore.ports import VectorIndex

DIM = 384
MODES = ("dense", "lexical", "hybrid")
COLLECTION = "kb_eval"


class _NoVersions:
    def get_many(self, doc_ids):
        return {}

    def set_many(self, versions):
        pass


def _events() -> list[KBChange]:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    return [
        KBChange(event_id=f"{a.doc_id}#v1", op="upsert", doc_id=a.doc_id, doc_version=1, title=a.title,
                 body_md=a.body_md, locale=a.locale, product=a.product, updated_at=now, ts_commit_ns=1)
        for a in generate_articles(load_sheet(SHEET_PATH))
    ]


def _searcher(index: VectorIndex, mode: str, vectors: dict[str, list[float]]) -> Callable[[Question], list]:
    def search(question: Question):
        query = SearchQuery(text=question.text, vector=vectors[question.qid], k=5, locale=question.locale,
                            mode=mode)
        return index.search(query)

    return search


def run_comparison(env: dict[str, str]) -> dict:
    model_dir = Path(env.get("MODEL_DIR", "models/multilingual-e5-small"))
    embedder = OnnxEmbedder(model_dir / "model_qint8_avx512_vnni.onnx", model_dir / "tokenizer.json")
    client = QdrantClient(url=env["QDRANT_URL"], timeout=60)
    if client.collection_exists(COLLECTION):
        client.delete_collection(COLLECTION)
    qdrant = QdrantIndex(client, COLLECTION, DIM)
    qdrant.ensure_collection()
    pgvector = PgVectorIndex(env["DATABASE_URL"])
    import psycopg

    with psycopg.connect(env["DATABASE_URL"]) as conn:
        conn.execute("TRUNCATE kb_chunks")

    started = time.perf_counter()
    result = process_batch(_events(), embedder=embedder, indexes=[qdrant, pgvector], versions=_NoVersions())
    index_s = time.perf_counter() - started

    questions = generate_questions(load_sheet(SHEET_PATH))
    embed_ms = []
    vectors = {}
    for q in questions:
        t = time.perf_counter()
        vectors[q.qid] = embedder.embed_query(q.text)
        embed_ms.append((time.perf_counter() - t) * 1000)

    runs: dict[str, dict[str, dict]] = {}
    for name, index in (("qdrant", qdrant), ("pgvector", pgvector)):
        runs[name] = {}
        for mode in MODES:
            report: Report = evaluate(questions, _searcher(index, mode, vectors), k=5)
            runs[name][mode] = report.to_dict()
    return {
        "questions": len(questions),
        "chunks": result.chunks_written,
        "index_seconds": round(index_s, 1),
        "query_embedding_ms": {"p50": percentile(embed_ms, 50), "p95": percentile(embed_ms, 95)},
        "runs": runs,
    }


def to_markdown(data: dict) -> str:
    lines = [
        "| Store | Mode | Recall@5 | Hit@5 | MRR | nDCG@10 | search p50 | search p95 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for store, modes in data["runs"].items():
        for mode, r in modes.items():
            o, lat = r["overall"], r["latency_ms"]
            lines.append(
                f"| {store} | {mode} | {o['recall@5']:.3f} | {o['hit@5']:.3f} | {o['mrr']:.3f} | "
                f"{o['ndcg@10']:.3f} | {lat['p50']:.1f} ms | {lat['p95']:.1f} ms |"
            )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Qdrant vs pgvector retrieval comparison")
    parser.add_argument("--out", type=Path, default=Path("docs/results/m3/retrieval.json"))
    args = parser.parse_args()
    env = {
        "DATABASE_URL": os.environ.get("DATABASE_URL", "postgresql://rag:rag@localhost:5432/rag"),
        "QDRANT_URL": os.environ.get("QDRANT_URL", "http://localhost:6333"),
        "MODEL_DIR": os.environ.get("MODEL_DIR", "models/multilingual-e5-small"),
    }
    data = run_comparison(env)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, indent=2), encoding="utf-8")
    args.out.with_suffix(".md").write_text(to_markdown(data) + "\n", encoding="utf-8")
    print(to_markdown(data))


if __name__ == "__main__":
    main()
