"""Composition root: `python -m rag_analytics.main --once` (or `--every 300`). Needs the `bigquery` extra and
Google credentials of the exporter service account (Terraform: roles/bigquery.dataEditor + jobUser)."""
import argparse
import os
import tempfile
import time
from pathlib import Path

from rag_analytics.export import BigQueryLoader, JsonWatermarks, Options, PgSource, export_once


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--every", type=float, default=300, help="seconds between passes")
    args = parser.parse_args()

    import psycopg
    from google.cloud import bigquery

    connection = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
    client = bigquery.Client(project=os.environ["GCP_PROJECT"])
    dataset = os.environ.get("BQ_DATASET", "rag_analytics")
    loader = BigQueryLoader(client, f"{os.environ['GCP_PROJECT']}.{dataset}")
    marks = JsonWatermarks(Path(os.environ.get("EXPORT_STATE", "export-state.json")))
    options = Options(export_question_text=os.environ.get("EXPORT_QUESTION_TEXT", "false").lower() == "true")
    with tempfile.TemporaryDirectory() as tmp:
        while True:
            print(export_once(PgSource(connection), loader, marks, Path(tmp), options=options), flush=True)
            if args.once:
                return
            time.sleep(args.every)


if __name__ == "__main__":
    main()
