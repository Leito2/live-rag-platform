"""Seam 10 (M6): what the ingest job measures per micro-batch (dashboard K1): size, duration, lag."""
from rag_ingest.metrics import IngestMetrics
from ragcore.adapters.prometheus import Registry
from ragcore.application.indexing import BatchResult


def scrape(metrics):
    out = {}
    for line in metrics.registry.render().splitlines():
        if not line.startswith("#"):
            name, _, value = line.rpartition(" ")
            out[name] = float(value)
    return out


def test_a_batch_updates_counters_duration_and_lag():
    metrics = IngestMetrics(Registry())
    result = BatchResult(received=5, indexed_docs=3, deleted_docs=1, stale=1, chunks_written=9,
                         oldest_commit_ns=10_000_000_000)

    metrics.observe(result, seconds=1.5, now_ns=14_000_000_000)

    seen = scrape(metrics)
    assert seen["rag_ingest_batches_total"] == 1
    assert seen["rag_ingest_events_total"] == 5
    assert seen['rag_ingest_docs_total{op="indexed"}'] == 3
    assert seen['rag_ingest_docs_total{op="deleted"}'] == 1
    assert seen['rag_ingest_docs_total{op="stale"}'] == 1
    assert seen["rag_ingest_chunks_total"] == 9
    assert seen["rag_ingest_batch_seconds_sum"] == 1.5
    assert seen["rag_ingest_last_lag_seconds"] == 4.0
    assert seen["rag_ingest_lag_seconds_count"] == 1 and seen["rag_ingest_lag_seconds_sum"] == 4.0


def test_an_empty_batch_leaves_the_lag_alone():
    metrics = IngestMetrics(Registry())
    first = BatchResult(3, 1, 0, 0, 2, oldest_commit_ns=1_000_000_000)
    metrics.observe(first, seconds=0.1, now_ns=3_000_000_000)

    metrics.observe(BatchResult(0, 0, 0, 0, 0, oldest_commit_ns=None), seconds=0.0, now_ns=9_000_000_000)

    assert scrape(metrics)["rag_ingest_last_lag_seconds"] == 2.0


def test_a_failed_batch_is_counted_for_the_alert():
    metrics = IngestMetrics(Registry())

    metrics.failed()

    assert scrape(metrics)["rag_ingest_batch_failures_total"] == 1
