"""Seam 6 (M1): real Postgres + real Redpanda. PLAN.md §12, M1 acceptance criteria:

* editing an article produces EXACTLY ONE event in ``kb-changes``;
* 0 changes are lost after killing the relay.

Runs its own compose project (``ragm1``) on non-default ports, so it can coexist with another stack.
Run with: make test-integration
"""
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from collections import Counter

import psycopg
import pytest
from fastapi.testclient import TestClient

from rag_admin.api import create_app
from rag_admin.service import ArticleService
from rag_admin.store_pg import PgStore

pytestmark = pytest.mark.integration

PG_PORT, KAFKA_PORT = 15432, 19092  # outside Windows' reserved ranges (netsh ... excludedportrange)
DSN = f"postgresql://rag:rag@localhost:{PG_PORT}/rag"
BOOTSTRAP = f"localhost:{KAFKA_PORT}"
COMPOSE = ["docker", "compose", "-p", "ragm1", "--profile", "ingest"]
ENV = {**os.environ, "POSTGRES_PORT": str(PG_PORT), "REDPANDA_PORT": str(KAFKA_PORT)}


def _docker_ready() -> bool:
    if not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "info"], capture_output=True).returncode == 0


@pytest.fixture(scope="module")
def stack():
    if not _docker_ready():
        pytest.skip("Docker is not available")
    up = [*COMPOSE, "up", "-d", "--wait", "postgres", "redpanda"]
    subprocess.run(up, check=True, env=ENV, timeout=600)
    yield
    subprocess.run([*COMPOSE, "down", "-v"], env=ENV, timeout=300)


@pytest.fixture
def client(stack):
    return TestClient(create_app(ArticleService(PgStore(DSN))))


def start_relay() -> subprocess.Popen:
    env = {**os.environ, "DATABASE_URL": DSN, "KAFKA_BOOTSTRAP": BOOTSTRAP}
    return subprocess.Popen(
        [sys.executable, "-m", "rag_outbox_relay.main"],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def put(client, doc_id, body="v1"):
    payload = {"title": "T", "body_md": body, "locale": "es", "product": "p"}
    r = client.put(f"/articles/{doc_id}", json=payload)
    assert r.status_code == 200
    return r.json()


def wait_until_drained(timeout_s: float = 30) -> int:
    """Rows still unsent after waiting for the relay to mark what it published."""
    deadline = time.monotonic() + timeout_s
    while True:
        with psycopg.connect(DSN) as conn:
            pending = conn.execute("SELECT count(*) FROM outbox WHERE sent_at IS NULL").fetchone()[0]
        if pending == 0 or time.monotonic() > deadline:
            return pending
        time.sleep(0.5)


def consume(prefix: str, expected: int, timeout_s: float) -> list[dict]:
    """Read ``kb-changes`` from the start; stop at ``expected`` distinct events (or on timeout)."""
    from confluent_kafka import Consumer

    consumer = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": f"test-{uuid.uuid4()}",
                         "auto.offset.reset": "earliest", "enable.auto.commit": False})
    consumer.subscribe(["kb-changes"])
    events: list[dict] = []
    deadline = time.monotonic() + timeout_s
    try:
        while time.monotonic() < deadline:
            msg = consumer.poll(0.5)
            if msg is None or msg.error():
                continue
            event = json.loads(msg.value())
            if event["doc_id"].startswith(prefix):
                assert msg.key().decode() == event["doc_id"]
                events.append(event)
            if len({e["event_id"] for e in events}) >= expected:
                break
    finally:
        consumer.close()
    return events


def test_an_edit_produces_exactly_one_event(client):
    relay = start_relay()
    try:
        created = put(client, "one-edit", "first")
        again = put(client, "one-edit", "first")  # identical content: must not emit anything
        assert (created["changed"], again["changed"]) == (True, False)

        # Asks for 2 events on purpose: the wait only ends at the timeout, so a wrong duplicate would show up.
        events = consume("one-edit", expected=2, timeout_s=25)
    finally:
        relay.kill()

    assert [e["event_id"] for e in events] == ["one-edit#v1"]
    with psycopg.connect(DSN) as conn:
        rows = conn.execute("SELECT count(*) FROM outbox WHERE doc_id = 'one-edit'").fetchone()[0]
    assert rows == 1


def test_killing_the_relay_loses_no_change(client):
    expected = set()
    relay = start_relay()
    try:
        for i in range(15):
            put(client, f"crash-{i:02d}")
            expected.add(f"crash-{i:02d}#v1")
        relay.kill()  # hard crash, mid-flight
        relay.wait()
        for i in range(15, 30):  # edits keep arriving while the relay is down
            put(client, f"crash-{i:02d}")
            expected.add(f"crash-{i:02d}#v1")
        put(client, "crash-00", "edited while down")
        expected.add("crash-00#v2")

        relay = start_relay()
        events = consume("crash-", expected=len(expected), timeout_s=90)
        pending = wait_until_drained()
    finally:
        relay.kill()

    seen = Counter(e["event_id"] for e in events)
    assert set(seen) == expected  # nothing lost (duplicates after a crash are allowed, same event_id)
    assert pending == 0


def test_article_and_outbox_row_are_written_together(client):
    for i in range(5):
        put(client, f"atomic-{i}")
        put(client, f"atomic-{i}", "second version")
    with psycopg.connect(DSN) as conn:
        versions = conn.execute(
            "SELECT sum(doc_version) FROM articles WHERE doc_id LIKE 'atomic-%'"
        ).fetchone()[0]
        outbox = conn.execute("SELECT count(*) FROM outbox WHERE doc_id LIKE 'atomic-%'").fetchone()[0]
    assert versions == outbox == 10
