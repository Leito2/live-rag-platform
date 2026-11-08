"""What the ingest job measures per micro-batch (dashboard K1): size, duration and lag.

Lag is how long the oldest event of the batch waited, from the Postgres commit (``ts_commit_ns``) to the
end of its indexing. It includes the relay, the topic and the Spark trigger: the part of freshness that the
pipeline owns (the probe measures the whole edit -> retrievable path).
"""
from ragcore.adapters.prometheus import Registry
from ragcore.application.indexing import BatchResult


class IngestMetrics:
    def __init__(self, registry: Registry):
        self.registry = registry
        self.batches = registry.counter("rag_ingest_batches_total", "Micro-batches processed.")
        self.failures = registry.counter("rag_ingest_batch_failures_total", "Micro-batches that raised.")
        self.events = registry.counter("rag_ingest_events_total", "Events received from the topic.")
        self.docs = registry.counter("rag_ingest_docs_total", "Documents by what the batch did with them.",
                                     ["op"])
        self.chunks = registry.counter("rag_ingest_chunks_total", "Chunks written to every index.")
        self.duration = registry.histogram("rag_ingest_batch_seconds", "Processing time of a micro-batch.",
                                           buckets=(0.1, 0.25, 0.5, 1, 2, 5, 10, 30))
        self.lag = registry.histogram("rag_ingest_lag_seconds", "Commit to indexed, per batch.",
                                      buckets=(0.5, 1, 2, 4, 8, 15, 30, 60, 120))
        self.last_lag = registry.gauge("rag_ingest_last_lag_seconds", "Lag of the latest non-empty batch.")

    def observe(self, result: BatchResult, *, seconds: float, now_ns: int) -> None:
        self.batches.inc()
        self.events.inc(result.received)
        self.docs.inc(result.indexed_docs, op="indexed")
        self.docs.inc(result.deleted_docs, op="deleted")
        self.docs.inc(result.stale, op="stale")
        self.chunks.inc(result.chunks_written)
        self.duration.observe(seconds)
        if result.oldest_commit_ns is not None:
            lag = max(0.0, (now_ns - result.oldest_commit_ns) / 1e9)
            self.lag.observe(lag)
            self.last_lag.set(lag)

    def failed(self) -> None:
        self.failures.inc()
