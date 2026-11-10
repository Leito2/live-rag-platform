"""`make obs-demo`: dashboards K2/K3 with real traffic on an 8 GB machine, no Spark, Redpanda or Ollama.

Docker: Qdrant + Prometheus + Grafana (~0.8 GB, project `ragobs`). On the host: the sibling gateway with its
`mock` model (keys generated here) and the API of this repo. Indexes the KB, sends questions for a few minutes
(answerable, paraphrased and unanswerable), checks that Prometheus saw the series, prints the URLs.

    uv run python scripts/obs_demo.py --minutes 3          (add --keep to leave it up for screenshots)
"""
import argparse
import hashlib
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

QDRANT_PORT, PROM_PORT, GRAFANA_PORT, GATEWAY_PORT, API_PORT = 16339, 19090, 13000, 18091, 18004
QDRANT_URL = f"http://localhost:{QDRANT_PORT}"
COMPOSE = ["docker", "compose", "-p", "ragobs", "--profile", "obs"]
GATEWAY_DIR = Path("..") / "llm-gateway"
ADMIN_KEY_FILE = Path("observability/admin.demo.key")
STOP_FILE = Path("observability/obs-demo.stop")
ROUTES = """aliases:
  fast:
    chain:
      - { provider: mock, model: "mock-fast" }
    max_tokens: 256
    cache: true
    semantic_cache: false
"""
QUESTIONS = [
    "¿Cuál es el límite diario de transferencias?", "What is the card replacement fee?",
    "¿Cuánto tarda la aprobación de un préstamo?", "How much is the monthly account fee?",
    "¿Cuánto cuesta una hipoteca?", "What is the weather in Lima today?",  # unanswerable: abstentions
]


def wait_http(url: str, seconds: int) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    sys.exit(f"{url} did not answer in {seconds}s")


class NoVersions:
    """No Postgres in this demo: every document is new."""

    def get_many(self, doc_ids):
        return {}

    def set_many(self, versions):
        pass


def index_kb() -> None:
    from datetime import UTC, datetime

    from qdrant_client import QdrantClient

    from kbgen.generator import generate_articles
    from kbgen.sheet import load_sheet
    from ragcore.adapters.onnx_embedder import OnnxEmbedder
    from ragcore.adapters.qdrant_index import QdrantIndex
    from ragcore.application.indexing import process_batch
    from ragcore.domain.contracts import KBChange

    model = Path("models/multilingual-e5-small")
    embedder = OnnxEmbedder(model / "model_qint8_avx512_vnni.onnx", model / "tokenizer.json", threads=2)
    index = QdrantIndex(QdrantClient(url=QDRANT_URL, timeout=60), "kb_live", embedder.dim)
    index.ensure_collection()  # the collection is named like the alias the API reads
    now = datetime.now(UTC)
    events = [KBChange(event_id=f"{a.doc_id}#v1", op="upsert", doc_id=a.doc_id, doc_version=1, title=a.title,
                       body_md=a.body_md, locale=a.locale, product=a.product, updated_at=now, ts_commit_ns=1)
              for a in generate_articles(load_sheet("kb/product_sheet.yaml"))]
    process_batch(events, embedder=embedder, indexes=[index], versions=NoVersions())


def start_gateway(work: Path, client_key: str, admin_key: str) -> subprocess.Popen:
    python = GATEWAY_DIR / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not python.exists():
        sys.exit("the sibling llm-gateway repo (with its .venv) is not available")
    (work / "clients.yaml").write_text(
        "clients:\n  rag-api: { key_sha256: \"" + hashlib.sha256(client_key.encode()).hexdigest()
        + "\", rpm: 100000, budget_usd_per_day: 0, allowed_aliases: [fast] }\n")
    (work / "routes.yaml").write_text(ROUTES)
    env = {**os.environ, "GW_ENV": "dev", "GW_CLIENTS_FILE": str(work / "clients.yaml"),
           "GW_ROUTES_FILE": str(work / "routes.yaml"), "GW_CACHE_BACKEND": "memory", "GW_EMBEDDER": "off",
           "GW_GUARDRAILS_MODE": "off", "GW_ACCESS_LOG": "false", "GW_RATE_LIMIT_BACKEND": "memory",
           "GW_BUDGET_BACKEND": "memory", "GW_RUN_BUDGET_USD": "0", "GW_OTEL_ENDPOINT": "http://127.0.0.1:9",
           "GW_ADMIN_KEY_SHA256": hashlib.sha256(admin_key.encode()).hexdigest()}
    process = subprocess.Popen(
        [str(python.resolve()), "-m", "uvicorn", "llm_gateway.main:app", "--host", "0.0.0.0",
         "--port", str(GATEWAY_PORT)], cwd=GATEWAY_DIR, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_http(f"http://127.0.0.1:{GATEWAY_PORT}/healthz", 60)
    return process


def main() -> None:
    import uvicorn

    from rag_api.main import build_app

    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=3)
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()

    admin_key, client_key = secrets.token_urlsafe(24), "gw_rag-api_" + secrets.token_hex(16)
    ADMIN_KEY_FILE.write_text(admin_key)
    env = {**os.environ, "QDRANT_PORT": str(QDRANT_PORT), "PROMETHEUS_PORT": str(PROM_PORT),
           "GRAFANA_PORT": str(GRAFANA_PORT), "PROMETHEUS_CONFIG": "./observability/prometheus.demo.yml",
           "PROMETHEUS_ADMIN_KEY": f"./{ADMIN_KEY_FILE.as_posix()}"}
    gateway = server = None
    try:
        subprocess.run([*COMPOSE, "up", "-d", "qdrant", "prometheus", "grafana"], check=True, env=env,
                       timeout=900)
        wait_http(f"{QDRANT_URL}/collections", 60)
        index_kb()
        with tempfile.TemporaryDirectory() as tmp:
            gateway = start_gateway(Path(tmp), client_key, admin_key)
            app = build_app({"QDRANT_URL": QDRANT_URL, "GATEWAY_URL": f"http://127.0.0.1:{GATEWAY_PORT}",
                             "GATEWAY_API_KEY": client_key, "MODEL_DIR": "models/multilingual-e5-small",
                             "AGENT": "graph"})
            server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=API_PORT, log_level="error"))
            threading.Thread(target=server.run, daemon=True).start()
            wait_http(f"http://127.0.0.1:{API_PORT}/healthz", 60)

            deadline, sent = time.monotonic() + args.minutes * 60, 0
            while time.monotonic() < deadline:
                question = QUESTIONS[sent % len(QUESTIONS)]
                httpx.post(f"http://127.0.0.1:{API_PORT}/ask", json={"question": question}, timeout=60)
                sent += 1
                time.sleep(1)
            time.sleep(6)  # one more scrape
            for query in ("rag_answers_total", "gw_requests_total"):
                url = f"http://localhost:{PROM_PORT}/api/v1/query"
                reply = httpx.get(url, params={"query": query}).json()
                print(f"{query}: {len(reply['data']['result'])} series in Prometheus")
            print(f"{sent} questions sent. Grafana http://localhost:{GRAFANA_PORT}  "
                  f"Prometheus http://localhost:{PROM_PORT}")
            if args.keep:
                STOP_FILE.unlink(missing_ok=True)
                print(f"Up. Create {STOP_FILE} to stop and clean up.", flush=True)
                while not STOP_FILE.exists():
                    time.sleep(1)
                STOP_FILE.unlink(missing_ok=True)
    finally:
        if server:
            server.should_exit = True
        if gateway:
            gateway.terminate()
            gateway.wait(15)
        ADMIN_KEY_FILE.unlink(missing_ok=True)
        if not args.keep:
            subprocess.run([*COMPOSE, "down", "-v"], env=env, timeout=300)


if __name__ == "__main__":
    main()
