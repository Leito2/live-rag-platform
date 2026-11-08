"""Generates the three Grafana dashboards of PLAN.md §8 (K1 freshness, K2 answers, K3 cost and cache).

    python observability/build_dashboards.py

The JSON files in grafana/dashboards/ are committed (Grafana provisions them as they are); this script keeps
them consistent and readable. `tests/test_observability.py` checks that every metric they query exists.
"""
import json
from pathlib import Path

OUT = Path(__file__).parent / "grafana" / "dashboards"
DS = {"type": "prometheus", "uid": "prometheus"}


def quantile(q: float, metric: str, by: str = "", window: str = "5m") -> str:
    group = f"le, {by}" if by else "le"
    return f"histogram_quantile({q}, sum by ({group}) (rate({metric}_bucket[{window}])))"


def panel(title, targets, x, y, w=12, h=8, unit="short", kind="timeseries", description="", thresholds=None):
    """targets: [(expr, legend)]."""
    steps = [{"color": "green", "value": None}] + [
        {"color": color, "value": value} for value, color in (thresholds or [])
    ]
    return {
        "type": kind, "title": title, "description": description, "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": [{"expr": e, "legendFormat": legend, "refId": chr(65 + i), "datasource": DS}
                    for i, (e, legend) in enumerate(targets)],
        "fieldConfig": {"defaults": {"unit": unit, "thresholds": {"mode": "absolute", "steps": steps}},
                        "overrides": []},
    }


def dashboard(uid, title, panels, description):
    return {
        "uid": uid, "title": title, "description": description, "schemaVersion": 39, "version": 1,
        "tags": ["live-rag"], "timezone": "browser", "refresh": "10s", "time": {"from": "now-30m", "to": "now"},
        "editable": True, "panels": [{**p, "id": i + 1} for i, p in enumerate(panels)],
    }


def k1() -> dict:
    fresh = "rag_freshness_seconds"
    lag = "rag_ingest_lag_seconds"
    return dashboard("k1-freshness", "K1 · Freshness & Ingestion", [
        panel("Freshness p50 / p95 by index (edit → retrievable)",
              [(quantile(0.5, fresh, "index"), "p50 {{index}}"), (quantile(0.95, fresh, "index"), "p95 {{index}}")],
              0, 0, unit="s", thresholds=[(10, "orange"), (30, "red")],
              description="The headline number. The alert fires when the p95 stays above 30 s."),
        panel("Latest freshness measurement", [("rag_freshness_last_seconds", "{{index}}")], 12, 0, unit="s",
              kind="stat", thresholds=[(10, "orange"), (30, "red")]),
        panel("Probes where an index never returned the edit",
              [("increase(rag_freshness_timeouts_total[15m])", "{{index}}")], 0, 8),
        panel("Ingest lag p50 / p95 (commit → indexed)",
              [(quantile(0.5, lag), "p50"), (quantile(0.95, lag), "p95")], 12, 8, unit="s",
              description="Part of the freshness the pipeline owns: relay, topic and the Spark trigger."),
        panel("Micro-batch duration p50 / p95",
              [(quantile(0.5, "rag_ingest_batch_seconds"), "p50"),
               (quantile(0.95, "rag_ingest_batch_seconds"), "p95")], 0, 16, unit="s"),
        panel("Events and chunks per second",
              [("rate(rag_ingest_events_total[1m])", "events"), ("rate(rag_ingest_chunks_total[1m])", "chunks")],
              12, 16, unit="ops"),
        panel("Documents by operation (per minute)",
              [("sum by (op) (increase(rag_ingest_docs_total[1m]))", "{{op}}")], 0, 24,
              description="`stale` counts replayed or out-of-order events that were ignored on purpose."),
        panel("Batch failures", [("increase(rag_ingest_batch_failures_total[15m])", "failures")], 12, 24,
              thresholds=[(1, "red")]),
    ], "How long an edit takes to become retrievable, and what the ingestion job is doing.")


def k2() -> dict:
    ttft, total = "rag_ttft_seconds", "rag_answer_seconds"
    answers = "sum(increase(rag_answers_total[5m]))"
    return dashboard("k2-answers", "K2 · Answers", [
        panel("Time to first token p50 / p95", [(quantile(0.5, ttft), "p50"), (quantile(0.95, ttft), "p95")],
              0, 0, unit="s", thresholds=[(3, "orange"), (6, "red")]),
        panel("Whole answer p50 / p95", [(quantile(0.5, total), "p50"), (quantile(0.95, total), "p95")],
              12, 0, unit="s"),
        panel("Answers per minute by outcome",
              [("sum by (outcome) (rate(rag_answers_total[5m])) * 60", "{{outcome}}")], 0, 8),
        panel("Abstention rate", [(f'sum(increase(rag_answers_total{{outcome="abstained"}}[5m])) / {answers}',
                                   "abstained")], 12, 8, unit="percentunit", kind="stat",
              description="Abstaining is the right answer when the KB has none; a spike means retrieval broke."),
        panel("Abstentions by reason", [("sum by (reason) (increase(rag_answers_total{outcome=\"abstained\"}[5m]))",
                                         "{{reason}}")], 0, 16),
        panel("Retraction rate", [(f"sum(increase(rag_retractions_total[5m])) / {answers}", "retracted")],
              12, 16, unit="percentunit", thresholds=[(0.1, "orange"), (0.25, "red")],
              description="Answers streamed and then taken back by the checks. High means: verify before streaming."),
        panel("Retrieval p95", [(quantile(0.95, "rag_retrieve_seconds"), "embed + search")], 0, 24, unit="s"),
        panel("Rewrites, errors, in flight",
              [("rate(rag_rewrites_total[5m])", "rewrites/s"), ("sum(rate(rag_errors_total[5m]))", "errors/s"),
               ("rag_requests_in_flight", "in flight")], 12, 24),
    ], "What users feel: speed, abstentions and retracted answers.")


def k3() -> dict:
    return dashboard("k3-cost-cache", "K3 · Cost & Cache", [
        panel("Tokens per minute by provider and direction",
              [("sum by (provider, direction) (rate(gw_tokens_total[5m])) * 60", "{{provider}} {{direction}}")],
              0, 0),
        panel("Money charged (USD, cumulative)", [("sum(gw_cost_usd_total)", "charged"),
                                                  ("sum(gw_cost_saved_usd_total)", "saved by the cache")],
              12, 0, unit="currencyUSD", description="The project spends $0: any charged amount is a bug."),
        panel("Cache hit rate", [('sum(increase(gw_cache_requests_total{result="hit"}[15m])) / '
                                  "sum(increase(gw_cache_requests_total[15m]))", "hits")],
              0, 8, unit="percentunit", kind="stat"),
        panel("Cache lookups by layer and result",
              [("sum by (layer, result) (increase(gw_cache_requests_total[5m]))", "{{layer}} {{result}}")],
              12, 8),
        panel("Budget remaining (USD)", [("gw_budget_remaining_usd", "{{scope}}")], 0, 16, unit="currencyUSD",
              kind="stat", thresholds=[]),
        panel("Fallbacks and breaker state", [("sum by (from, to) (increase(gw_fallbacks_total[15m]))", "fallback {{from}} → {{to}}"),
                                              ("gw_breaker_state", "breaker {{provider}}")], 12, 16),
    ], "What the LLM gateway spends and what its cache saves (scraped from the gateway).")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, build in (("k1-freshness", k1), ("k2-answers", k2), ("k3-cost-cache", k3)):
        (OUT / f"{name}.json").write_text(json.dumps(build(), indent=2) + "\n", encoding="utf-8")
        print("wrote", OUT / f"{name}.json")


if __name__ == "__main__":
    main()
