"""The probe's measurements as Prometheus metrics (dashboard K1; alert when the p95 passes 30 s)."""
from collections.abc import Sequence

from rag_freshness.probe import Measurement
from ragcore.adapters.prometheus import Registry


class ProbeMetrics:
    def __init__(self, registry: Registry, indexes: Sequence[str]):
        self.registry, self.indexes = registry, list(indexes)
        self.probes = registry.counter("rag_freshness_probes_total", "Probes run (one edit each).")
        self.timeouts = registry.counter("rag_freshness_timeouts_total",
                                         "Probes in which an index never returned the edit.", ["index"])
        self.seconds = registry.histogram("rag_freshness_seconds", "Edit committed to retrievable.",
                                          ["index"], buckets=(0.5, 1, 2, 4, 6, 8, 12, 20, 30))
        self.last = registry.gauge("rag_freshness_last_seconds", "Latest measurement.", ["index"])
        for name in self.indexes:  # show 0 instead of an absent series until the first event
            self.timeouts.inc(0, index=name)

    def observe(self, found: Sequence[Measurement]) -> None:
        self.probes.inc()
        for m in found:
            self.seconds.observe(m.seconds, index=m.index_name)
            self.last.set(m.seconds, index=m.index_name)
        reached = {m.index_name for m in found}
        for name in self.indexes:
            if name not in reached:
                self.timeouts.inc(index=name)
