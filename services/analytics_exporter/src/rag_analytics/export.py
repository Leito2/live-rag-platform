"""Postgres -> Parquet -> BigQuery load jobs (PLAN.md §15.3).

One pass (`export_once`) per table: read the rows newer than the watermark, shape them like the BigQuery
table, write one Parquet file, load it, and only then move the watermark. Load jobs are free, and a load job
id derived from the table and the row range makes a retry after a crash idempotent (BigQuery refuses a second
job with the same id), so the export is at-least-once on the wire and exactly-once in the table.

Privacy (PLAN §15.4): the question text leaves Postgres only when `export_question_text` is true; otherwise
only its hash does. Both ports are injected: the tests use a fake source and a fake BigQuery client.
"""
import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import duckdb


class Source(Protocol):
    def fetch(self, sql: str, params: Sequence[Any]) -> list[dict[str, Any]]: ...


class Loader(Protocol):
    def load_parquet(self, path: Path, table: str, *, job_id: str) -> None: ...


class Watermarks(Protocol):
    def get(self, table: str) -> int: ...
    def set(self, table: str, value: int) -> None: ...


@dataclass(frozen=True)
class TableSpec:
    name: str  # BigQuery table
    sql: str  # Postgres query: `id > %s ORDER BY id LIMIT %s`, must return `id` plus the source columns
    columns: tuple[tuple[str, str], ...]  # (BigQuery column, DuckDB type): the Parquet schema
    shape: Callable[[dict[str, Any], "Options"], dict[str, Any]]


@dataclass(frozen=True)
class Options:
    export_question_text: bool = False
    config: str = "agent"  # qa_log does not record the configuration: the exporter stamps it
    locale: str = "und"  # nor the language


def _qa_row(row: dict[str, Any], options: Options) -> dict[str, Any]:
    question = row["question"]
    return {
        "ts": row["created_at"],
        "question_hash": hashlib.sha256(question.strip().lower().encode()).hexdigest(),
        "question_text": question if options.export_question_text else None,
        "topic": None,
        "locale": options.locale,
        "config": options.config,
        "abstained": bool(row["abstained"]),
        "n_citations": len(row["citations"] or []) if isinstance(row["citations"], list) else None,
        "ttft_ms": None,
        "latency_ms": None,
        "tokens_in": None,
        "tokens_out": None,
        "cost_usd": row["cost_usd"],
        "cache_layer": None,
        "feedback": row["feedback"],
    }


def _freshness_row(row: dict[str, Any], options: Options) -> dict[str, Any]:
    return {k: row[k] for k in ("doc_id", "doc_version", "index_name", "ts_commit", "ts_indexed",
                                "ts_retrievable")}


TABLES = (
    TableSpec(
        "freshness_events",
        "SELECT id, doc_id, doc_version, index_name, ts_commit, ts_indexed, ts_retrievable "
        "FROM freshness_events WHERE id > %s ORDER BY id LIMIT %s",
        (("doc_id", "VARCHAR"), ("doc_version", "BIGINT"), ("index_name", "VARCHAR"),
         ("ts_commit", "TIMESTAMPTZ"), ("ts_indexed", "TIMESTAMPTZ"), ("ts_retrievable", "TIMESTAMPTZ")),
        _freshness_row,
    ),
    TableSpec(
        "qa_events",
        "SELECT id, question, citations, abstained, cost_usd, feedback, created_at "
        "FROM qa_log WHERE id > %s ORDER BY id LIMIT %s",
        (("ts", "TIMESTAMPTZ"), ("question_hash", "VARCHAR"), ("question_text", "VARCHAR"),
         ("topic", "VARCHAR"), ("locale", "VARCHAR"), ("config", "VARCHAR"), ("abstained", "BOOLEAN"),
         ("n_citations", "BIGINT"), ("ttft_ms", "BIGINT"), ("latency_ms", "BIGINT"),
         ("tokens_in", "BIGINT"), ("tokens_out", "BIGINT"), ("cost_usd", "DECIMAL(10,6)"),
         ("cache_layer", "VARCHAR"), ("feedback", "BIGINT")),
        _qa_row,
    ),
)


def write_parquet(spec: TableSpec, rows: list[dict[str, Any]], path: Path) -> None:
    """DuckDB writes the file (no pyarrow needed); the declared types are the BigQuery schema."""
    con = duckdb.connect()
    ddl = ", ".join(f"{name} {kind}" for name, kind in spec.columns)
    con.execute(f"CREATE TABLE t ({ddl})")
    names = [name for name, _ in spec.columns]
    con.executemany(f"INSERT INTO t VALUES ({', '.join('?' * len(names))})",
                    [[row[n] for n in names] for row in rows])
    path.parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY t TO '{path.as_posix()}' (FORMAT PARQUET)")
    con.close()


def export_once(source: Source, loader: Loader, marks: Watermarks, out_dir: Path, *,
                options: Options | None = None, batch_size: int = 5000) -> dict[str, int]:
    """Rows exported per table. A failed load leaves that table's watermark where it was."""
    options = options or Options()
    exported: dict[str, int] = {}
    for spec in TABLES:
        start = marks.get(spec.name)
        fetched = source.fetch(spec.sql, (start, batch_size))
        if not fetched:
            exported[spec.name] = 0
            continue
        last = max(row["id"] for row in fetched)
        path = out_dir / f"{spec.name}-{start + 1}-{last}.parquet"
        write_parquet(spec, [spec.shape(row, options) for row in fetched], path)
        loader.load_parquet(path, spec.name, job_id=f"export-{spec.name}-{start + 1}-{last}")
        marks.set(spec.name, last)
        path.unlink(missing_ok=True)
        exported[spec.name] = len(fetched)
    return exported


class JsonWatermarks:
    """Watermarks in a small JSON file, so a restart resumes where it stopped."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> dict[str, int]:
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def get(self, table: str) -> int:
        return self._read().get(table, 0)

    def set(self, table: str, value: int) -> None:
        data = self._read()
        data[table] = value
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data), encoding="utf-8")


class BigQueryLoader:
    """Load jobs are free (PLAN §15.2). `client` is a `google.cloud.bigquery.Client`, injected."""

    def __init__(self, client: Any, dataset: str,
                 job_config_factory: Callable[[], Any] | None = None) -> None:
        self.client, self.dataset = client, dataset
        self._config = job_config_factory or _default_job_config

    def load_parquet(self, path: Path, table: str, *, job_id: str) -> None:
        with path.open("rb") as handle:
            job = self.client.load_table_from_file(handle, f"{self.dataset}.{table}",
                                                   job_config=self._config(), job_id=job_id)
        job.result()  # raises on failure: the watermark must not move


def _default_job_config() -> Any:
    from google.cloud import bigquery

    return bigquery.LoadJobConfig(source_format=bigquery.SourceFormat.PARQUET,
                                  write_disposition=bigquery.WriteDisposition.WRITE_APPEND)


class PgSource:
    def __init__(self, connection: Any) -> None:
        self.connection = connection

    def fetch(self, sql: str, params: Sequence[Any]) -> list[dict[str, Any]]:
        from psycopg.rows import dict_row

        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(sql, params)
            return list(cursor.fetchall())
