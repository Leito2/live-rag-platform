"""Seam 3 (M3): Qdrant vs pgvector over the whole generated KB with the real e5 model (PLAN.md §12 M3).

Own compose project (``ragm3``) on free ports. Writes the comparison to ``docs/results/m3/`` (git-ignored; the
README quotes the numbers). Run with: make eval-retrieval
"""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from qdrant_client import QdrantClient

pytestmark = pytest.mark.integration

PORTS = {"POSTGRES_PORT": 15435, "QDRANT_PORT": 16335}
DSN = f"postgresql://rag:rag@localhost:{PORTS['POSTGRES_PORT']}/rag"
QDRANT_URL = f"http://localhost:{PORTS['QDRANT_PORT']}"
COMPOSE = ["docker", "compose", "-p", "ragm3", "--profile", "ingest"]
ENV = {**os.environ, **{k: str(v) for k, v in PORTS.items()}}
MODEL = Path("models/multilingual-e5-small/tokenizer.json")


@pytest.fixture(scope="module")
def stack():
    if not shutil.which("docker") or subprocess.run(["docker", "info"], capture_output=True).returncode:
        pytest.skip("Docker is not available")
    if not MODEL.exists():
        pytest.skip("embedding model not downloaded")
    subprocess.run([*COMPOSE, "up", "-d", "--wait", "postgres", "qdrant"], check=True, env=ENV, timeout=600)
    client = QdrantClient(url=QDRANT_URL, timeout=60)
    for _ in range(60):
        try:
            client.get_collections()
            break
        except Exception:
            time.sleep(1)
    yield
    subprocess.run([*COMPOSE, "down", "-v"], env=ENV, timeout=300)


def test_both_stores_retrieve_the_right_articles_and_the_comparison_is_recorded(stack):
    from rag_eval.compare import run_comparison, to_markdown

    data = run_comparison({"DATABASE_URL": DSN, "QDRANT_URL": QDRANT_URL,
                           "MODEL_DIR": "models/multilingual-e5-small"})

    out = Path("docs/results/m3")
    out.mkdir(parents=True, exist_ok=True)
    (out / "retrieval.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    (out / "retrieval.md").write_text(to_markdown(data) + "\n", encoding="utf-8")
    print("\n" + to_markdown(data))

    for store in ("qdrant", "pgvector"):
        hybrid = data["runs"][store]["hybrid"]["overall"]
        assert hybrid["hit@5"] >= 0.9, f"{store} hybrid finds the right article for <90% of the questions"
    qdrant_hits = data["runs"]["qdrant"]["hybrid"]["overall"]["hit@5"]
    pg_hits = data["runs"]["pgvector"]["hybrid"]["overall"]["hit@5"]
    assert abs(qdrant_hits - pg_hits) < 0.05, "same vectors, so the stores should land close to each other"
