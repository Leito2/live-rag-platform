"""Seam 6 (M4): question -> SSE answer over the real stack: Qdrant, the e5 model, the real llm-gateway.

Own compose project (``ragm4``). The gateway is the sibling repo ``../llm-gateway`` run from its own venv with
a routes file that points the ``fast`` alias at its deterministic ``mock`` provider, so the run costs $0 and
needs no network. Records the first TTFT figure in ``docs/results/m4/`` (git-ignored). Run: make ttft-demo
"""
import hashlib
import json
import os
import secrets
import shutil
import statistics
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import uvicorn
from qdrant_client import QdrantClient

pytestmark = pytest.mark.integration

PORTS = {"POSTGRES_PORT": 15436, "QDRANT_PORT": 16336}
QDRANT_URL = f"http://localhost:{PORTS['QDRANT_PORT']}"
DSN = f"postgresql://rag:rag@localhost:{PORTS['POSTGRES_PORT']}/rag"
COMPOSE = ["docker", "compose", "-p", "ragm4", "--profile", "ingest"]
ENV = {**os.environ, **{k: str(v) for k, v in PORTS.items()}}
MODEL = Path("models/multilingual-e5-small/tokenizer.json")
GATEWAY_DIR = Path("..") / "llm-gateway"
GATEWAY_PORT, API_PORT = 18088, 18001
ROUTES = """aliases:
  fast:
    chain:
      - { provider: mock, model: "mock-fast" }
    max_tokens: 256
    semantic_cache: false
  judge:
    chain:
      - { provider: mock, model: "mock-judge" }
    max_tokens: 16
    cache: false
    semantic_cache: false
"""


def wait_http(url, seconds, headers=None):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=2, headers=headers).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    pytest.fail(f"{url} did not answer in {seconds}s")


@pytest.fixture(scope="module")
def kb():
    if not shutil.which("docker") or subprocess.run(["docker", "info"], capture_output=True).returncode:
        pytest.skip("Docker is not available")
    if not MODEL.exists():
        pytest.skip("embedding model not downloaded")
    subprocess.run([*COMPOSE, "up", "-d", "--wait", "postgres", "qdrant"], check=True, env=ENV, timeout=600)
    wait_http(f"{QDRANT_URL}/collections", 60)
    from kbgen.generator import generate_articles
    from kbgen.sheet import load_sheet
    from rag_ingest.runtime import build_components
    from ragcore.application.indexing import process_batch
    from ragcore.domain.contracts import KBChange

    components = build_components({"QDRANT_URL": QDRANT_URL, "DATABASE_URL": DSN,
                                   "MODEL_DIR": "models/multilingual-e5-small"})
    now = datetime.now(UTC)
    events = [
        KBChange(event_id=f"{a.doc_id}#v1", op="upsert", doc_id=a.doc_id, doc_version=1, title=a.title,
                 body_md=a.body_md, locale=a.locale, product=a.product, updated_at=now, ts_commit_ns=1)
        for a in generate_articles(load_sheet("kb/product_sheet.yaml"))
    ]
    process_batch(events, embedder=components.embedder, indexes=components.indexes,
                  versions=components.versions)
    yield QdrantClient(url=QDRANT_URL, timeout=60)
    subprocess.run([*COMPOSE, "down", "-v"], env=ENV, timeout=300)


@pytest.fixture(scope="module")
def gateway(tmp_path_factory):
    python = GATEWAY_DIR / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not python.exists():
        pytest.skip("the sibling llm-gateway repo (with its .venv) is not available")
    work = tmp_path_factory.mktemp("gateway")
    key = "gw_rag-api_" + secrets.token_urlsafe(24).replace("-", "a").replace("_", "b")
    (work / "clients.yaml").write_text(
        "clients:\n  rag-api: { key_sha256: \"" + hashlib.sha256(key.encode()).hexdigest()
        + "\", rpm: 100000, budget_usd_per_day: 0, allowed_aliases: [fast, judge] }\n"
    )
    (work / "routes.yaml").write_text(ROUTES)
    env = {**os.environ, "GW_ENV": "dev", "GW_CLIENTS_FILE": str(work / "clients.yaml"),
           "GW_ROUTES_FILE": str(work / "routes.yaml"), "GW_CACHE_BACKEND": "off", "GW_EMBEDDER": "off",
           "GW_GUARDRAILS_MODE": "off", "GW_ACCESS_LOG": "false",
           # the gateway's own .env points these at a Redis host that only exists in its compose stack;
           # every request would wait for DNS and connection timeouts (~2.7 s) before answering
           "GW_RATE_LIMIT_BACKEND": "memory", "GW_BUDGET_BACKEND": "memory", "GW_RUN_BUDGET_USD": "0",
           "GW_OTEL_ENDPOINT": "http://127.0.0.1:9"}
    process = subprocess.Popen(
        [str(python.resolve()), "-m", "uvicorn", "llm_gateway.main:app", "--port", str(GATEWAY_PORT)],
        cwd=GATEWAY_DIR, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        wait_http(f"http://127.0.0.1:{GATEWAY_PORT}/healthz", 60)
        yield f"http://127.0.0.1:{GATEWAY_PORT}", key
    finally:
        process.terminate()
        process.wait(15)


@pytest.fixture(scope="module", params=["graph", "basic"])
def api(request, kb, gateway):
    """The API in both modes: the LangGraph agent (default) and the basic one-retrieval-one-generation RAG."""
    from rag_api.main import build_app

    url, key = gateway
    port = API_PORT + ("graph", "basic").index(request.param)
    app = build_app({"QDRANT_URL": QDRANT_URL, "GATEWAY_URL": url, "GATEWAY_API_KEY": key,
                     "MODEL_DIR": "models/multilingual-e5-small", "AGENT": request.param})
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    wait_http(f"http://127.0.0.1:{port}/healthz", 30)
    yield SimpleNamespace(url=f"http://127.0.0.1:{port}", mode=request.param)
    server.should_exit = True
    thread.join(10)


def ask(base, question, **extra):
    """POST /ask and return [(event, data)] plus the wall-clock seconds until the first token event."""
    events, first_token, name = [], None, None
    started = time.perf_counter()
    with httpx.stream("POST", f"{base}/ask", json={"question": question, **extra}, timeout=60) as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                if name == "token" and first_token is None:
                    first_token = time.perf_counter() - started
                events.append((name, json.loads(line[5:])))
    return events, first_token


def test_a_spanish_question_streams_status_tokens_citations_and_done(api):
    question = "¿Qué valor tiene el límite diario de transferencias en Transferencias?"
    events, first_token = ask(api.url, question)

    names = [n for n, _ in events]
    assert names[0] == "status" and names[-1] == "done"
    assert "token" in names and names.index("token") < names.index("citations")
    citations = next(d for n, d in events if n == "citations")["citations"]
    assert citations, "the mock model echoes the sources, so the answer cites at least one"
    assert citations[0]["doc_id"].startswith("transfers-daily_limit-"), citations[0]
    assert citations[0]["title"], "Qdrant payload carries the title"
    done = events[-1][1]
    assert done["abstained"] is False and done["ttft_ms"] and done["tokens_out"]
    assert first_token is not None


def test_an_english_question_is_answered_from_english_articles(api):
    events, _ = ask(api.url, "What is the card replacement fee?")

    citations = next(d for n, d in events if n == "citations")["citations"]
    assert citations and all(c["doc_id"].endswith("-en") for c in citations)


def test_ttft_is_measured_over_twenty_questions(api):
    """M4 acceptance: TTFT measured locally. Retrieval (embed + search) plus the gateway's first token."""
    questions = ["What is the daily transfer limit?", "¿Cuánto cuesta reponer una tarjeta?",
                 "How long does a loan approval take?", "¿Cuál es la comisión mensual de la cuenta?"] * 5
    client_ms, server_ms, retrieve_ms = [], [], []
    for question in questions:
        events, first_token = ask(api.url, question)
        done = events[-1][1]
        client_ms.append(first_token * 1000)
        server_ms.append(done["ttft_ms"])
        retrieve_ms.append(done["retrieve_ms"])

    def p(values, pct):
        ordered = sorted(values)
        return ordered[max(0, -(-len(ordered) * pct // 100) - 1)]

    result = {"n": len(questions),
              "client_first_token_ms": {"p50": statistics.median(client_ms), "p95": p(client_ms, 95)},
              "server_ttft_ms": {"p50": statistics.median(server_ms), "p95": p(server_ms, 95)},
              "retrieve_ms": {"p50": statistics.median(retrieve_ms), "p95": p(retrieve_ms, 95)}}
    out = Path("docs/results/m4")
    out.mkdir(parents=True, exist_ok=True)
    path = out / "ttft.json"
    merged = json.loads(path.read_text()) if path.exists() and api.mode != "graph" else {}
    merged[api.mode] = result  # "graph" runs first and starts the file over; "basic" adds its entry
    path.write_text(json.dumps(merged, indent=2), encoding="utf-8")
    print(f"\nTTFT [{api.mode}]", json.dumps(result))
    assert result["server_ttft_ms"]["p95"] < 3000


@pytest.mark.anyio
async def test_the_evaluation_harness_runs_end_to_end_on_the_real_stack(kb, gateway, tmp_path):
    """M5 plumbing: `make eval-full` on the gateway's mock model (the numbers mean nothing, the flow must)."""
    from rag_eval.full import run_full

    url, key = gateway
    env = {"QDRANT_URL": QDRANT_URL, "GATEWAY_URL": url, "GATEWAY_API_KEY": key, "GATEWAY_ALIAS": "fast",
           "JUDGE_ALIAS": "judge", "MODEL_DIR": "models/multilingual-e5-small"}

    summaries = await run_full(env, n=12, seed=7, configs=["basic", "agent"], out=tmp_path, judge=True,
                               make_label_sheet=True)

    assert set(summaries) == {"basic", "agent"}
    for summary in summaries.values():
        assert summary["n"] == 12 and summary["error_rate"] == 0.0
        assert summary["ttft_ms"]["p95"] > 0
    runs = [json.loads(line) for line in (tmp_path / "runs.jsonl").read_text().splitlines()]
    assert [r["name"] for r in runs] == ["basic", "agent"] and "correct_rate" in runs[0]["metrics"]
    assert "| agent |" in (tmp_path / "summary.md").read_text()
    assert (tmp_path / "to_label.csv").exists() and (tmp_path / "judged.json").exists()
