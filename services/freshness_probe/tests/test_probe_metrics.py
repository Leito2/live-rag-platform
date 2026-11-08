"""Seam 10 (M6): the probe's measurements as Prometheus metrics (dashboard K1, alert on p95 > 30 s)."""
from datetime import UTC, datetime, timedelta

from rag_freshness.metrics import ProbeMetrics
from rag_freshness.probe import Measurement
from ragcore.adapters.prometheus import Registry

T0 = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)


def found(index, seconds):
    return Measurement("freshness-probe", 1, index, T0, T0 + timedelta(seconds=seconds))


def scrape(metrics):
    out = {}
    for line in metrics.registry.render().splitlines():
        if not line.startswith("#"):
            name, _, value = line.rpartition(" ")
            out[name] = float(value)
    return out


def test_each_index_gets_its_own_histogram_and_last_value():
    metrics = ProbeMetrics(Registry(), indexes=["qdrant", "pgvector"])

    metrics.observe([found("qdrant", 3.5), found("pgvector", 4.0)])

    seen = scrape(metrics)
    assert seen['rag_freshness_seconds_sum{index="qdrant"}'] == 3.5
    assert seen['rag_freshness_seconds_count{index="pgvector"}'] == 1
    assert seen['rag_freshness_last_seconds{index="pgvector"}'] == 4.0
    assert seen["rag_freshness_probes_total"] == 1


def test_an_index_that_never_found_the_marker_counts_as_a_timeout():
    metrics = ProbeMetrics(Registry(), indexes=["qdrant", "pgvector"])

    metrics.observe([found("qdrant", 2.0)])

    seen = scrape(metrics)
    assert seen['rag_freshness_timeouts_total{index="pgvector"}'] == 1
    assert seen['rag_freshness_timeouts_total{index="qdrant"}'] == 0
