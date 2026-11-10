"""Seam 13 (M6b): the exporter against a fake Postgres source and a fake BigQuery client. No GCP."""
from datetime import UTC, datetime
from decimal import Decimal

import duckdb
import pytest

from rag_analytics.export import BigQueryLoader, JsonWatermarks, Options, export_once

NOW = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)


class FakeSource:
    """Serves rows by `id > watermark`, like the real query does."""

    def __init__(self, tables):
        self.tables = tables

    def fetch(self, sql, params):
        after, limit = params
        table = "freshness_events" if "FROM freshness_events" in sql else "qa_log"
        return [r for r in self.tables[table] if r["id"] > after][:limit]


class FakeLoader:
    def __init__(self, fail=False):
        self.loads, self.fail = [], fail

    def load_parquet(self, path, table, *, job_id):
        if self.fail:
            raise RuntimeError("load failed")
        con = duckdb.connect()
        self.loads.append((table, job_id, con.execute(f"SELECT * FROM '{path.as_posix()}'").fetchall()))


class Marks(dict):
    def get(self, table, default=0):
        return super().get(table, default)

    def set(self, table, value):
        self[table] = value


def qa(i, text="¿Cuánto cuesta una tarjeta?", citations=None):
    cited = citations if citations is not None else [{"doc_id": "d1"}]
    return {"id": i, "question": text, "citations": cited,
            "abstained": False, "cost_usd": Decimal("0.001234"), "feedback": 1, "created_at": NOW}


def fresh(i):
    return {"id": i, "doc_id": "d1", "doc_version": i, "index_name": "qdrant", "ts_commit": NOW,
            "ts_indexed": NOW, "ts_retrievable": NOW}


def tables(n_qa=3, n_fresh=2):
    return {"qa_log": [qa(i) for i in range(1, n_qa + 1)],
            "freshness_events": [fresh(i) for i in range(1, n_fresh + 1)]}


def test_rows_are_exported_once_and_the_watermark_moves(tmp_path):
    source, loader, marks = FakeSource(tables()), FakeLoader(), Marks()

    first = export_once(source, loader, marks, tmp_path)
    second = export_once(source, loader, marks, tmp_path)

    assert first == {"freshness_events": 2, "qa_events": 3}
    assert second == {"freshness_events": 0, "qa_events": 0}
    assert marks == {"freshness_events": 2, "qa_events": 3}
    assert [job for _, job, _ in loader.loads] == ["export-freshness_events-1-2", "export-qa_events-1-3"]
    assert not list(tmp_path.iterdir()), "the Parquet files are temporary"


def test_the_question_text_never_leaves_unless_allowed(tmp_path):
    for allowed in (False, True):
        loader = FakeLoader()
        options = Options(export_question_text=allowed)
        export_once(FakeSource(tables(1, 0)), loader, Marks(), tmp_path, options=options)
        (_, _, rows), = loader.loads
        text, hashed = rows[0][2], rows[0][1]
        assert (text is not None) is allowed
        assert len(hashed) == 64 and "tarjeta" not in hashed


def test_the_same_question_in_another_case_has_the_same_hash(tmp_path):
    loader = FakeLoader()
    source = FakeSource({"qa_log": [qa(1, "Hola"), qa(2, "  HOLA ")], "freshness_events": []})

    export_once(source, loader, Marks(), tmp_path)

    (_, _, rows), = loader.loads
    assert rows[0][1] == rows[1][1]


def test_a_failed_load_leaves_the_watermark_and_the_next_pass_retries_the_same_range(tmp_path):
    source, marks = FakeSource(tables()), Marks()

    with pytest.raises(RuntimeError):
        export_once(source, FakeLoader(fail=True), marks, tmp_path)
    assert marks == {}

    loader = FakeLoader()
    export_once(source, loader, marks, tmp_path)
    first_job = loader.loads[0][1]
    assert first_job == "export-freshness_events-1-2", "same job id: BigQuery dedups"


def test_batches_are_capped(tmp_path):
    source, loader, marks = FakeSource(tables(5, 0)), FakeLoader(), Marks()

    export_once(source, loader, marks, tmp_path, batch_size=2)
    export_once(source, loader, marks, tmp_path, batch_size=2)

    assert marks["qa_events"] == 4 and [len(r) for _, _, r in loader.loads] == [2, 2]


def test_watermarks_survive_a_restart(tmp_path):
    JsonWatermarks(tmp_path / "state.json").set("qa_events", 41)

    assert JsonWatermarks(tmp_path / "state.json").get("qa_events") == 41
    assert JsonWatermarks(tmp_path / "state.json").get("freshness_events") == 0


def test_the_bigquery_loader_sends_the_file_with_a_deterministic_job_id(tmp_path):
    calls = []

    class Job:
        def result(self):
            calls.append("result")

    class Client:
        def load_table_from_file(self, handle, destination, *, job_config, job_id):
            calls.append((handle.read(4), destination, job_config, job_id))
            return Job()

    path = tmp_path / "x.parquet"
    path.write_bytes(b"PAR1....")

    loader = BigQueryLoader(Client(), "proj.rag_analytics", lambda: "CONFIG")
    loader.load_parquet(path, "qa_events", job_id="j-1")

    assert calls == [(b"PAR1", "proj.rag_analytics.qa_events", "CONFIG", "j-1"), "result"]
