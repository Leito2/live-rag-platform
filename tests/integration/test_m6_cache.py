"""Seam 12 (M6): ADR-0003 end to end. A cached answer is dropped only after the index holds the edit.

Real Qdrant, the real e5 model and the real llm-gateway (sibling repo, mock provider, in-memory exact cache).
Own compose project (``ragm6``). Sequence on one question:

1. ask                                  -> answer A1, cached under the documents it cites
2. edit a cited article, NO invalidation -> ask -> still A1: the stale answer the ADR is about
3. edit again, WITH invalidation         -> ask -> the new text
"""
import hashlib
import os
import secrets
import shutil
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

pytestmark = pytest.mark.integration

PORTS = {"POSTGRES_PORT": 15438, "QDRANT_PORT": 16338}
QDRANT_URL = f"http://localhost:{PORTS['QDRANT_PORT']}"
DSN = f"postgresql://rag:rag@localhost:{PORTS['POSTGRES_PORT']}/rag"
COMPOSE = ["docker", "compose", "-p", "ragm6", "--profile", "ingest"]
ENV = {**os.environ, **{k: str(v) for k, v in PORTS.items()}}
MODEL = Path("models/multilingual-e5-small/tokenizer.json")
GATEWAY_DIR = Path("..") / "llm-gateway"
GATEWAY_PORT, API_PORT = 18090, 18003
ROUTES = """aliases:
  fast:
    chain:
      - { provider: mock, model: "mock-fast" }
    max_tokens: 256
    cache: true
    semantic_cache: false
"""
QUESTION = "¿Cuánto cuesta reponer una tarjeta?"


def wait_http(url, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    pytest.fail(f"{url} did not answer in {seconds}s")


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    if not shutil.which("docker") or subprocess.run(["docker", "info"], capture_output=True).returncode:
        pytest.skip("Docker is not available")
    if not MODEL.exists():
        pytest.skip("embedding model not downloaded")
    python = GATEWAY_DIR / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not python.exists():
        pytest.skip("the sibling llm-gateway repo (with its .venv) is not available")

    subprocess.run([*COMPOSE, "up", "-d", "--wait", "postgres", "qdrant"], check=True, env=ENV, timeout=600)
    wait_http(f"{QDRANT_URL}/collections", 60)
    work = tmp_path_factory.mktemp("gateway")
    key = "gw_rag-api_" + secrets.token_urlsafe(24).replace("-", "a").replace("_", "b")
    (work / "clients.yaml").write_text(
        "clients:\n  rag-api: { key_sha256: \"" + hashlib.sha256(key.encode()).hexdigest()
        + "\", rpm: 100000, budget_usd_per_day: 0, allowed_aliases: [fast] }\n"
    )
    (work / "routes.yaml").write_text(ROUTES)
    env = {**os.environ, "GW_ENV": "dev", "GW_CLIENTS_FILE": str(work / "clients.yaml"),
           "GW_ROUTES_FILE": str(work / "routes.yaml"), "GW_CACHE_BACKEND": "memory", "GW_EMBEDDER": "off",
           "GW_GUARDRAILS_MODE": "off", "GW_ACCESS_LOG": "false", "GW_RATE_LIMIT_BACKEND": "memory",
           "GW_BUDGET_BACKEND": "memory", "GW_RUN_BUDGET_USD": "0",
           "GW_OTEL_ENDPOINT": "http://127.0.0.1:9"}
    gateway = subprocess.Popen(
        [str(python.resolve()), "-m", "uvicorn", "llm_gateway.main:app", "--port", str(GATEWAY_PORT)],
        cwd=GATEWAY_DIR, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    server = thread = None
    try:
        wait_http(f"http://127.0.0.1:{GATEWAY_PORT}/healthz", 60)
        from rag_api.main import build_app
        from rag_ingest.runtime import build_components

        gateway_url = f"http://127.0.0.1:{GATEWAY_PORT}"
        components = build_components({"QDRANT_URL": QDRANT_URL, "DATABASE_URL": DSN,
                                       "MODEL_DIR": "models/multilingual-e5-small",
                                       "GATEWAY_URL": gateway_url,
                                       "GATEWAY_API_KEY": key})
        assert components.invalidator is not None
        app = build_app({"QDRANT_URL": QDRANT_URL, "GATEWAY_URL": gateway_url, "GATEWAY_API_KEY": key,
                         "MODEL_DIR": "models/multilingual-e5-small", "AGENT": "basic"})
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=API_PORT, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        wait_http(f"http://127.0.0.1:{API_PORT}/healthz", 30)
        yield SimpleNamespace(components=components, api=f"http://127.0.0.1:{API_PORT}")
    finally:
        if server:
            server.should_exit = True
            thread.join(10)
        gateway.terminate()
        gateway.wait(15)
        subprocess.run([*COMPOSE, "down", "-v"], env=ENV, timeout=300)


def index(stack, events, *, invalidate):
    from ragcore.application.indexing import process_batch

    c = stack.components
    process_batch(events, embedder=c.embedder, indexes=c.indexes, versions=c.versions,
                  invalidator=c.invalidator if invalidate else None)


def change(article, version, body):
    from ragcore.domain.contracts import KBChange

    return KBChange(event_id=f"{article.doc_id}#v{version}", op="upsert", doc_id=article.doc_id,
                    doc_version=version, title=article.title, body_md=body, locale=article.locale,
                    product=article.product, updated_at=datetime.now(UTC), ts_commit_ns=version)


def ask(stack):
    """The final answer text and the documents it cites."""
    import json

    text, cited, name = "", [], None
    request = {"question": QUESTION, "locale": "es"}
    with httpx.stream("POST", f"{stack.api}/ask", json=request, timeout=60) as response:
        for line in response.iter_lines():
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:])
                if name == "token":
                    text += data["text"]
                elif name == "citations":
                    cited = [c["doc_id"] for c in data["citations"]]
    return text, cited


def test_a_cached_answer_survives_an_edit_until_the_invalidation_runs_after_indexing(stack):
    from kbgen.generator import generate_articles
    from kbgen.sheet import load_sheet

    articles = {a.doc_id: a for a in generate_articles(load_sheet("kb/product_sheet.yaml"))}
    index(stack, [change(a, 1, a.body_md) for a in articles.values()], invalidate=False)

    first, cited = ask(stack)
    assert cited, "the mock echoes the sources, so the answer cites at least one"
    article = articles[cited[0]]

    edited = article.body_md + "\n\nActualización: el valor pasa a USD 7777.\n"
    index(stack, [change(article, 2, edited)], invalidate=False)
    still_cached, _ = ask(stack)
    assert still_cached == first and "7777" not in still_cached, "cache must be on, or this proves nothing"

    index(stack, [change(article, 3, edited)], invalidate=True)
    fresh, _ = ask(stack)
    assert "7777" in fresh and fresh != first
