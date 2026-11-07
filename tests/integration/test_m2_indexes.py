"""Seam 2 (M2): the two index adapters against real Qdrant and real pgvector (PLAN.md §4, ADR-4).

One contract, two implementations: every test runs on both. A last group runs the whole indexing use case
over the real adapters. Own compose project (``ragm2``) on non-default ports: ``make test-integration``.
"""
import math
import os
import random
import shutil
import subprocess
import time
from datetime import UTC, datetime

import psycopg
import pytest
from qdrant_client import QdrantClient

from ragcore.adapters.pg_versions import PgVersionStore
from ragcore.adapters.pgvector_index import PgVectorIndex
from ragcore.adapters.qdrant_index import QdrantIndex
from ragcore.application.indexing import process_batch
from ragcore.domain.chunks import Chunk, EmbeddedChunk
from ragcore.domain.contracts import KBChange
from ragcore.domain.search import SearchQuery

pytestmark = pytest.mark.integration

PG_PORT, QDRANT_PORT = 15433, 16333
DSN = f"postgresql://rag:rag@localhost:{PG_PORT}/rag"
COMPOSE = ["docker", "compose", "-p", "ragm2", "--profile", "ingest"]
ENV = {**os.environ, "POSTGRES_PORT": str(PG_PORT), "QDRANT_PORT": str(QDRANT_PORT)}
DIM = 384
NOW = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)


def vec(seed: str) -> list[float]:
    rng = random.Random(seed)
    v = [rng.gauss(0, 1) for _ in range(DIM)]
    norm = math.sqrt(sum(x * x for x in v))
    return [x / norm for x in v]


class HashEmbedder:
    """Deterministic stand-in for the ONNX model: same text, same vector."""

    dim = DIM

    def embed_passages(self, texts):
        return [vec(t) for t in texts]

    def embed_query(self, text):
        return vec(text)


def chunk(doc_id, index=0, text="plain text", locale="es", version=1):
    c = Chunk(doc_id, index, version, "T", text, locale, "p", NOW)
    return EmbeddedChunk(c, vec(f"{doc_id}#{index}{text}"))


@pytest.fixture(scope="module")
def stack():
    if not shutil.which("docker") or subprocess.run(["docker", "info"], capture_output=True).returncode:
        pytest.skip("Docker is not available")
    subprocess.run([*COMPOSE, "up", "-d", "--wait", "postgres", "qdrant"], check=True, env=ENV, timeout=600)
    client = QdrantClient(url=f"http://localhost:{QDRANT_PORT}", timeout=60)
    for _ in range(60):
        try:
            client.get_collections()
            break
        except Exception:
            time.sleep(1)
    yield client
    subprocess.run([*COMPOSE, "down", "-v"], env=ENV, timeout=300)


@pytest.fixture
def clean(stack):
    with psycopg.connect(DSN) as conn:
        conn.execute("TRUNCATE kb_chunks, indexed_versions")
    for c in stack.get_collections().collections:
        stack.delete_collection(c.name)
    return stack


@pytest.fixture(params=["qdrant", "pgvector"])
def index(request, clean):
    if request.param == "qdrant":
        idx = QdrantIndex(clean, "kb_test", DIM)
        idx.ensure_collection()
        return idx
    return PgVectorIndex(DSN)


def ids(hits):
    return [(h.chunk.doc_id, h.chunk.chunk_index) for h in hits]


def test_searching_with_a_chunks_own_vector_returns_it_first(index):
    index.upsert([chunk("a", text="alpha"), chunk("b", text="beta"), chunk("c", text="gamma")])

    hits = index.search(SearchQuery(text="nothing relevant", vector=vec("b#0beta"), k=3))

    assert ids(hits)[0] == ("b", 0)


def test_a_rare_token_is_found_lexically_even_with_an_unrelated_vector(index):
    marker = "FRESHNESS-3f2a9c1e-77ab"
    index.upsert([chunk("a", text="common words"), chunk("m", text=f"canary {marker} canary"),
                  chunk("c", text="other words")])

    hits = index.search(SearchQuery(text=marker, vector=vec("unrelated"), k=3))

    assert ids(hits)[0] == ("m", 0)


def test_upserting_the_same_chunks_twice_does_not_duplicate(index):
    batch = [chunk("a", 0), chunk("a", 1, text="second")]
    index.upsert(batch)
    index.upsert(batch)

    assert index.count() == 2


def test_delete_doc_removes_every_chunk_and_trailing_delete_keeps_the_head(index):
    index.upsert([chunk("a", i, text=f"part {i}") for i in range(3)] + [chunk("b", 0)])

    index.delete_doc("a", from_chunk_index=1)
    assert index.count() == 2

    index.delete_doc("a")
    assert index.count() == 1


def test_locale_filter_excludes_other_languages(index):
    index.upsert([chunk("es1", text="tarjeta", locale="es"), chunk("en1", text="tarjeta", locale="en")])

    hits = index.search(SearchQuery(text="tarjeta", vector=vec("q"), k=5, locale="en"))

    assert {h.chunk.doc_id for h in hits} == {"en1"}


def test_dense_mode_ignores_the_text_and_lexical_mode_ignores_the_vector(index):
    index.upsert([chunk("a", text="alpha qqaaa"), chunk("b", text="beta qqbbb")])

    dense = index.search(SearchQuery(text="qqbbb", vector=vec("a#0alpha qqaaa"), k=2,
                                     mode="dense"))
    lexical = index.search(SearchQuery(text="qqbbb", vector=vec("a#0alpha qqaaa"), k=2,
                                       mode="lexical"))

    assert ids(dense)[0] == ("a", 0)  # the vector decides
    assert ids(lexical) == [("b", 0)]  # only chunks that share a term with the text come back


def test_lexical_search_matches_a_question_that_shares_only_some_of_its_words(index):
    index.upsert([chunk("a", text="límite diario de retiro en cajero 800"),
                  chunk("b", text="plazo de entrega")])
    question = "¿Cuál es el límite diario de retiro con la tarjeta en el extranjero?"

    hits = index.search(SearchQuery(text=question, vector=vec("x"), k=3, locale="es", mode="lexical"))

    assert ids(hits)[:1] == [("a", 0)]


def event(doc_id, version, body="## Fees\nfee text\n\n## Limits\nlimit text\n", op="upsert"):
    return KBChange(event_id=f"{doc_id}#v{version}", op=op, doc_id=doc_id, doc_version=version,
                    title="Title", body_md="" if op == "delete" else body, locale="es", product="p",
                    updated_at=NOW, ts_commit_ns=1)


def test_the_indexing_use_case_keeps_qdrant_and_pgvector_identical(clean):
    qdrant = QdrantIndex(clean, "kb_test", DIM)
    qdrant.ensure_collection()
    pgvector, versions = PgVectorIndex(DSN), PgVersionStore(DSN)

    def run(events):
        return process_batch(events, embedder=HashEmbedder(), indexes=[qdrant, pgvector], versions=versions)

    run([event("a", 1), event("b", 1)])
    assert (qdrant.count(), pgvector.count()) == (4, 4)

    run([event("a", 2, body="## Fees\nshort now\n")])  # edit: shrinks 2 -> 1 chunk
    assert (qdrant.count(), pgvector.count()) == (3, 3)

    result = run([event("a", 1)])  # late old event
    assert result.stale == 1 and (qdrant.count(), pgvector.count()) == (3, 3)

    run([event("b", 2, op="delete")])
    assert (qdrant.count(), pgvector.count()) == (1, 1)
    assert versions.get_many(["a", "b"]) == {"a": 2, "b": 2}


def test_blue_green_alias_swap_switches_searches_to_the_new_collection(clean):
    old, new = QdrantIndex(clean, "kb_v1", DIM), QdrantIndex(clean, "kb_v2", DIM)
    old.ensure_collection()
    new.ensure_collection()
    old.upsert([chunk("old", text="old")])
    new.upsert([chunk("new", text="new")])
    live = QdrantIndex(clean, "kb_live", DIM)

    old.swap_alias("kb_live", "kb_v1")
    first = live.search(SearchQuery(text="x", vector=vec("x"), k=5))
    old.swap_alias("kb_live", "kb_v2")
    second = live.search(SearchQuery(text="x", vector=vec("x"), k=5))

    assert {h.chunk.doc_id for h in first} == {"old"}
    assert {h.chunk.doc_id for h in second} == {"new"}
