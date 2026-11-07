"""Composition root of the outbox relay: wires Postgres + Kafka and runs the loop.

Wakes up on ``LISTEN outbox`` (the Admin API notifies on every write) and polls every second as a backup.
A Postgres advisory lock keeps a single relay running, which preserves per-document order.
"""
import logging
import os
import time

import psycopg

from rag_outbox_relay.kafka_publisher import KafkaPublisher, ensure_topics
from rag_outbox_relay.pg_source import PgOutbox
from rag_outbox_relay.relay import relay_once

log = logging.getLogger("outbox_relay")
LOCK_KEY = 7_340_001
PURGE_EVERY_S = 600
LOCK_WAIT_S = 20


def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    dsn = os.environ["DATABASE_URL"]
    bootstrap = os.environ["KAFKA_BOOTSTRAP"]
    ensure_topics(bootstrap)
    source, publisher = PgOutbox(dsn), KafkaPublisher(bootstrap)

    with psycopg.connect(dsn, autocommit=True) as listener:
        # After a crash Postgres may need a few seconds to notice the dead session and free the lock.
        for _ in range(LOCK_WAIT_S):
            if listener.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]:
                break
            time.sleep(1)
        else:
            raise SystemExit("another outbox relay is already running")
        listener.execute("LISTEN outbox")
        log.info("relay started")
        last_purge = time.monotonic()
        while True:
            while (sent := relay_once(source, publisher)) > 0:
                log.info("published %d events", sent)
            if time.monotonic() - last_purge > PURGE_EVERY_S:
                log.info("purged %d old outbox rows", source.purge_sent())
                last_purge = time.monotonic()
            for _ in listener.notifies(timeout=1.0, stop_after=1):
                pass


if __name__ == "__main__":
    run()
