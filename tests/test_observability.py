"""Seam 11 (M6): dashboards, alerts and scrape targets only refer to metrics that something really exports.

A renamed counter would otherwise leave a dashboard panel empty and an alert silent, and nobody would notice
until the day they were needed.
"""
import json
import re
from pathlib import Path

import pytest
import yaml

pytest.importorskip("fastapi")
pytest.importorskip("rag_ingest")
pytest.importorskip("rag_freshness")

from rag_api.metrics import ApiMetrics  # noqa: E402
from rag_freshness.metrics import ProbeMetrics  # noqa: E402
from rag_ingest.metrics import IngestMetrics  # noqa: E402
from ragcore.adapters.prometheus import Registry  # noqa: E402

OBS = Path(__file__).resolve().parents[1] / "observability"
# Exported by the sibling llm-gateway (telemetry/metrics.py); K3 reads them through its /metrics.
GATEWAY_METRICS = {
    "gw_requests_total", "gw_ttft_seconds", "gw_request_seconds", "gw_tokens_total", "gw_cost_usd_total",
    "gw_cost_saved_usd_total", "gw_cache_requests_total", "gw_cache_similarity", "gw_fallbacks_total",
    "gw_budget_remaining_usd", "gw_breaker_state", "gw_in_flight",
}
METRIC = re.compile(r"\b((?:rag|gw)_[a-z_]+)")


def our_metrics() -> set[str]:
    registry = Registry()
    ApiMetrics(registry)
    IngestMetrics(registry)
    ProbeMetrics(registry, indexes=["qdrant"])
    return set(registry.names())


def base_name(name: str) -> str:
    return re.sub(r"_(bucket|sum|count)$", "", name)


def used_in(text: str) -> set[str]:
    return {base_name(m) for m in METRIC.findall(text)}


def known() -> set[str]:
    return our_metrics() | GATEWAY_METRICS


DASHBOARDS = sorted((OBS / "grafana" / "dashboards").glob("*.json"))


@pytest.mark.parametrize("path", DASHBOARDS, ids=lambda p: p.stem)
def test_every_dashboard_query_uses_an_existing_metric(path):
    dashboard = json.loads(path.read_text(encoding="utf-8"))
    exprs = [t["expr"] for p in dashboard["panels"] for t in p["targets"]]

    assert exprs, "a dashboard without queries is a placeholder"
    assert used_in(" ".join(exprs)) <= known(), used_in(" ".join(exprs)) - known()


def test_the_three_dashboards_of_the_plan_exist():
    uids = {json.loads(p.read_text(encoding="utf-8"))["uid"]
            for p in (OBS / "grafana" / "dashboards").glob("*.json")}

    assert uids == {"k1-freshness", "k2-answers", "k3-cost-cache"}


def test_every_alert_uses_an_existing_metric_and_the_plans_four_alerts_exist():
    rules = yaml.safe_load((OBS / "alerts.yml").read_text(encoding="utf-8"))["groups"][0]["rules"]

    assert used_in(" ".join(r["expr"] for r in rules)) <= known()
    assert {r["alert"] for r in rules} >= {"FreshnessP95High", "IngestLagGrowing", "RetractionRateHigh",
                                           "GatewayBudgetAbove80Percent"}


def test_prometheus_scrapes_the_four_sources_the_compose_file_names():
    config = yaml.safe_load((OBS / "prometheus.yml").read_text(encoding="utf-8"))
    targets = {t for job in config["scrape_configs"] for c in job["static_configs"] for t in c["targets"]}
    compose = (OBS.parent / "docker-compose.yml").read_text(encoding="utf-8")

    assert targets == {"api:8000", "spark-ingest:9108", "freshness-probe:9109", "llm-gateway:8080"}
    for service in ("api", "spark-ingest", "freshness-probe", "llm-gateway", "prometheus", "grafana"):
        assert re.search(rf"^  {service}:", compose, re.M), f"{service} missing from docker-compose.yml"
