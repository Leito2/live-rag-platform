"""Seam 8 (M6): a tiny Prometheus registry (counters, gauges, histograms) and its text exposition format."""
import threading

from ragcore.adapters.prometheus import Registry


def lines(registry):
    return registry.render().splitlines()


def test_a_counter_renders_help_type_and_one_line_per_label_set():
    registry = Registry()
    answers = registry.counter("rag_answers_total", "Answers by outcome.", ["outcome"])

    answers.inc(outcome="answered")
    answers.inc(outcome="answered")
    answers.inc(2, outcome="abstained")

    assert lines(registry) == [
        "# HELP rag_answers_total Answers by outcome.",
        "# TYPE rag_answers_total counter",
        'rag_answers_total{outcome="answered"} 2',
        'rag_answers_total{outcome="abstained"} 2',
    ]


def test_a_metric_without_labels_renders_a_bare_line_and_starts_at_zero():
    registry = Registry()
    registry.counter("rag_errors_total", "Errors.")

    assert lines(registry)[-1] == "rag_errors_total 0"


def test_a_gauge_keeps_the_last_value():
    registry = Registry()
    lag = registry.gauge("rag_ingest_lag_seconds", "Lag of the last batch.")

    lag.set(3.5)
    lag.set(1.25)

    assert lines(registry)[-1] == "rag_ingest_lag_seconds 1.25"


def test_a_histogram_renders_cumulative_buckets_sum_and_count():
    registry = Registry()
    ttft = registry.histogram("rag_ttft_seconds", "Time to first token.", buckets=(0.5, 1, 2))

    for value in (0.2, 0.7, 0.7, 5):
        ttft.observe(value)

    assert lines(registry)[2:] == [
        'rag_ttft_seconds_bucket{le="0.5"} 1',
        'rag_ttft_seconds_bucket{le="1"} 3',
        'rag_ttft_seconds_bucket{le="2"} 3',
        'rag_ttft_seconds_bucket{le="+Inf"} 4',
        "rag_ttft_seconds_sum 6.6",
        "rag_ttft_seconds_count 4",
    ]


def test_label_values_are_escaped():
    registry = Registry()
    registry.counter("c_total", "C.", ["reason"]).inc(reason='say "hi"\nnow\\')

    assert lines(registry)[-1] == r'c_total{reason="say \"hi\"\nnow\\"} 1'


def test_registering_a_name_twice_returns_the_same_metric():
    registry = Registry()

    assert registry.counter("x_total", "X.") is registry.counter("x_total", "X.")


def test_concurrent_increments_are_not_lost():
    registry = Registry()
    counter = registry.counter("n_total", "N.")

    def work():
        for _ in range(1000):
            counter.inc()

    threads = [threading.Thread(target=work) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert lines(registry)[-1] == "n_total 8000"


def test_the_scrape_server_answers_with_the_registry_text():
    import urllib.request

    from ragcore.adapters.prometheus import serve

    registry = Registry()
    registry.counter("served_total", "Served.").inc(3)
    server = serve(registry, port=0)
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/metrics", timeout=5) as response:
            body = response.read().decode()
            assert response.headers["Content-Type"].startswith("text/plain")
        assert "served_total 3" in body
    finally:
        server.shutdown()
