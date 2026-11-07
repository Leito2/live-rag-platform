"""Seam 4 (M2): the whole live pipeline, real services in Docker (PLAN.md §4.1, §12 M2 acceptance).

Admin API -> Postgres outbox -> relay -> Redpanda -> Spark foreachBatch -> Qdrant + pgvector.
The four cases of §4.1 plus the dead-letter queue. Own compose project (``ragm2s``) on free ports.
Run with: make test-integration  (first run builds the images; Spark needs ~1.5 GB of RAM)
"""
import json
import os
import shutil
import subprocess
import time
import uuid

import httpx
import psycopg
import pytest
from qdrant_client import QdrantClient, models

pytestmark = pytest.mark.integration

PORTS = {"POSTGRES_PORT": 15434, "REDPANDA_PORT": 19093, "QDRANT_PORT": 16334, "ADMIN_PORT": 18001}
DSN = f"postgresql://rag:rag@localhost:{PORTS['POSTGRES_PORT']}/rag"
BOOTSTRAP = f"localhost:{PORTS['REDPANDA_PORT']}"
ADMIN = f"http://localhost:{PORTS['ADMIN_PORT']}"
COMPOSE = ["docker", "compose", "-p", "ragm2s", "--profile", "ingest"]
ENV = {**os.environ, **{k: str(v) for k, v in PORTS.items()}}
SERVICES = ["postgres", "qdrant", "redpanda", "admin", "outbox-relay", "spark-ingest"]
THREE = "## Fees\nfees {m}\n\n## Limits\nlimits {m}\n\n## Deadlines\ndeadlines {m}\n"


@pytest.fixture(scope="module")
def stack():
    if not shutil.which("docker") or subprocess.run(["docker", "info"], capture_output=True).returncode:
        pytest.skip("Docker is not available")
    if not os.path.exists("models/multilingual-e5-small/tokenizer.json"):
        pytest.skip("embedding model not downloaded")
    subprocess.run([*COMPOSE, "up", "-d", "--wait", *SERVICES], check=True, env=ENV, timeout=900)
    wait_for_http(f"{ADMIN}/healthz", 90)
    yield
    logs = subprocess.run([*COMPOSE, "logs", "--tail", "40", "spark-ingest"], env=ENV,
                          capture_output=True, text=True)
    print(logs.stdout[-3000:])
    subprocess.run([*COMPOSE, "down", "-v"], env=ENV, timeout=300)


@pytest.fixture(scope="module")
def qdrant(stack):
    client = QdrantClient(url=f"http://localhost:{PORTS['QDRANT_PORT']}")

    def alias_ready():
        try:
            return "kb_live" in {a.alias_name for a in client.get_aliases().aliases}
        except Exception:
            return False

    wait_for(alias_ready, 180, "the Spark job to create the kb_live alias")
    return client


def put(doc_id, body, title="Title"):
    r = httpx.put(f"{ADMIN}/articles/{doc_id}", timeout=30,
                  json={"title": title, "body_md": body, "locale": "es", "product": "p"})
    r.raise_for_status()
    return r.json()


def pg_chunks(doc_id):
    with psycopg.connect(DSN) as conn:
        rows = conn.execute("SELECT chunk_index FROM kb_chunks WHERE doc_id = %s ORDER BY 1", (doc_id,))
        return [r[0] for r in rows.fetchall()]


def qdrant_chunks(client, doc_id):
    flt = models.Filter(must=[models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id))])
    try:
        points, _ = client.scroll("kb_live", scroll_filter=flt, limit=100, with_payload=True)
    except Exception:  # the alias does not exist until the Spark job starts
        return []
    return sorted(p.payload["chunk_index"] for p in points)


def wait_for_http(url, timeout_s):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=3).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(1)
    pytest.fail(f"{url} did not answer in {timeout_s}s")


def wait_for(condition, timeout_s, what):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.5)
    pytest.fail(f"timed out waiting for {what}")


def both(client, doc_id):
    return qdrant_chunks(client, doc_id), pg_chunks(doc_id)


def test_case_1_new_article_appears_in_both_indexes(qdrant):
    started = time.monotonic()
    put("spark-new", THREE.format(m="alpha"))
    # The first batch also waits for the JVM and the model to start: generous timeout.
    wait_for(lambda: both(qdrant, "spark-new") == ([0, 1, 2], [0, 1, 2]), 240, "3 chunks in both indexes")
    print(f"\nfirst article indexed after {time.monotonic() - started:.1f}s (includes Spark start-up)")


def test_case_2_edit_updates_chunks_and_removes_the_leftovers(qdrant):
    put("spark-edit", THREE.format(m="beta"))
    wait_for(lambda: both(qdrant, "spark-edit") == ([0, 1, 2], [0, 1, 2]), 60, "initial 3 chunks")

    put("spark-edit", "## Fees\nonly one section now\n")

    wait_for(lambda: both(qdrant, "spark-edit") == ([0], [0]), 60, "leftover chunks removed")


def test_case_3_delete_removes_every_chunk(qdrant):
    put("spark-del", THREE.format(m="gamma"))
    wait_for(lambda: both(qdrant, "spark-del") == ([0, 1, 2], [0, 1, 2]), 60, "initial chunks")

    r = httpx.delete(f"{ADMIN}/articles/spark-del", timeout=30)
    assert r.status_code == 200

    wait_for(lambda: both(qdrant, "spark-del") == ([], []), 60, "all chunks deleted")


def test_case_4_a_late_old_event_is_ignored(qdrant):
    from confluent_kafka import Producer

    put("spark-late", "## S\nversion one text\n")
    put("spark-late", "## S\nversion two text\n")
    wait_for(lambda: pg_versions("spark-late") == 2, 60, "version 2 indexed")
    before = (qdrant_chunks(qdrant, "spark-late"), chunk_text("spark-late"))

    old = {"event_id": "spark-late#v1", "op": "upsert", "doc_id": "spark-late", "doc_version": 1,
           "title": "Title", "body_md": "## S\nSTALE OLD TEXT\n", "locale": "es", "product": "p",
           "updated_at": "2026-01-01T00:00:00Z", "ts_commit_ns": 1}
    producer = Producer({"bootstrap.servers": BOOTSTRAP})
    producer.produce("kb-changes", key=b"spark-late", value=json.dumps(old).encode())
    producer.flush(10)
    time.sleep(10)  # several 2-second micro-batches

    assert (qdrant_chunks(qdrant, "spark-late"), chunk_text("spark-late")) == before
    assert "STALE" not in chunk_text("spark-late")
    assert pg_versions("spark-late") == 2


def test_invalid_events_go_to_the_dlq_and_do_not_stop_the_stream(qdrant):
    from confluent_kafka import Consumer, Producer

    garbage = f"not-json-{uuid.uuid4()}"
    producer = Producer({"bootstrap.servers": BOOTSTRAP})
    producer.produce("kb-changes", key=b"garbage", value=garbage.encode())
    producer.flush(10)

    consumer = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": f"t-{uuid.uuid4()}",
                         "auto.offset.reset": "earliest"})
    consumer.subscribe(["dlq"])
    seen = False
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and not seen:
        msg = consumer.poll(1.0)
        seen = bool(msg and not msg.error() and msg.value().decode() == garbage)
    consumer.close()
    assert seen, "the invalid event never reached the dlq"

    put("spark-after-dlq", "## S\nstill indexing\n")
    wait_for(lambda: both(qdrant, "spark-after-dlq") == ([0], [0]), 60, "indexing continues after the dlq")


def test_both_indexes_end_with_the_same_point_ids(qdrant):
    flt = None
    points, _ = qdrant.scroll("kb_live", scroll_filter=flt, limit=1000)
    q_ids = {str(p.id) for p in points}
    with psycopg.connect(DSN) as conn:
        pg_ids = {str(r[0]) for r in conn.execute("SELECT point_id FROM kb_chunks").fetchall()}
    assert q_ids == pg_ids and q_ids


def test_blue_green_reindex_builds_a_new_collection_and_swaps_the_alias(qdrant):
    from rag_ingest.reindex import reindex

    def ids(collection):
        points, _ = qdrant.scroll(collection, limit=2000)
        return {str(p.id) for p in points}

    before = ids("kb_live")
    assert before, "nothing indexed to re-index"
    env = {"DATABASE_URL": DSN, "QDRANT_URL": f"http://localhost:{PORTS['QDRANT_PORT']}",
           "MODEL_DIR": "models/multilingual-e5-small"}

    new_name = reindex(env)

    assert new_name == "kb_v2"
    aliases = {a.alias_name: a.collection_name for a in qdrant.get_aliases().aliases}
    assert aliases["kb_live"] == "kb_v2"
    assert ids("kb_v2") >= before  # same live articles (+ any edited while it ran)
    put("spark-after-swap", "## S\nindexed after the swap\n")
    wait_for(lambda: both(qdrant, "spark-after-swap") == ([0], [0]), 60, "writes reach the new collection")
    in_new = {p.payload["doc_id"] for p in qdrant.scroll("kb_v2", limit=2000)[0]}
    assert "spark-after-swap" in in_new


def pg_versions(doc_id):
    with psycopg.connect(DSN) as conn:
        row = conn.execute("SELECT doc_version FROM indexed_versions WHERE doc_id = %s", (doc_id,)).fetchone()
    return row[0] if row else 0


def chunk_text(doc_id):
    with psycopg.connect(DSN) as conn:
        rows = conn.execute("SELECT text FROM kb_chunks WHERE doc_id = %s ORDER BY chunk_index", (doc_id,))
        return " | ".join(r[0] for r in rows.fetchall())


def test_freshness_p95_is_measured_end_to_end(stack, qdrant):
    """M2 acceptance: the first freshness number (PLAN.md §12). 20 probes, 2 s apart."""
    from rag_freshness.main import Probe, run_probes, summarize

    env = {"ADMIN_URL": ADMIN, "DATABASE_URL": DSN, "QDRANT_URL": f"http://localhost:{PORTS['QDRANT_PORT']}"}
    summary = summarize(run_probes(Probe(env), n=20, every_s=2))

    print("FRESHNESS", json.dumps(summary))
    assert set(summary) == {"qdrant", "pgvector"}
    assert all(s["n"] == 20 for s in summary.values()), "some probes timed out"
    assert all(s["p95_s"] < 15 for s in summary.values())
    with psycopg.connect(DSN) as conn:
        stored = conn.execute("SELECT count(*) FROM freshness_events").fetchone()[0]
    assert stored == 40
