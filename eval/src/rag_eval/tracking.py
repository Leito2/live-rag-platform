"""Run tracking: numbers only, to a JSONL file always and to MLflow when it is installed (PLAN.md §14.1).

Evaluation runs never record document or answer text: only numeric metrics and primitive parameters. The
JSONL file is the fallback that always works; MLflow adds comparable runs when the optional dependency exists.
"""
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

EXPERIMENT = "live-rag"


def flatten_metrics(summary: Mapping[str, Any], prefix: str = "") -> dict[str, float]:
    """Dotted names for every numeric leaf; strings and other non-numbers are dropped on purpose."""
    flat: dict[str, float] = {}
    for key, value in summary.items():
        name = f"{prefix}{key}"
        if isinstance(value, Mapping):
            flat.update(flatten_metrics(value, f"{name}."))
        elif isinstance(value, bool):
            continue
        elif isinstance(value, int | float):
            flat[name] = float(value)
    return flat


def _default_mlflow():
    try:
        import mlflow
    except ImportError:
        return None
    return mlflow


def log_run(
    name: str, params: Mapping[str, Any], summary: Mapping[str, Any], *, sink: Path, mlflow: Any = ...
) -> None:
    """Append the run to ``sink`` (JSONL) and, if MLflow is available, log it there too."""
    metrics = flatten_metrics(summary)
    clean_params = {k: v for k, v in params.items() if isinstance(v, str | int | float | bool)}
    record = {"name": name, "at": datetime.now(UTC).isoformat(), "params": clean_params, "metrics": metrics}
    sink.parent.mkdir(parents=True, exist_ok=True)
    with sink.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    client = _default_mlflow() if mlflow is ... else mlflow
    if client is None:
        return
    client.set_experiment(EXPERIMENT)
    with client.start_run(run_name=name):
        client.log_params(clean_params)
        client.log_metrics(metrics)
