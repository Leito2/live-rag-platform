"""`make eval-full`: bring up the real stack, run the M5 evaluation with a local Ollama model, tear it down.

Own compose project (`ragm5`: Postgres 15437, Qdrant 16337), the sibling `../llm-gateway` run from its
own venv with a temporary routes file: alias `fast` (answers) -> Ollama `qwen3:1.7b`, alias `judge` -> Ollama
`gemma3:4b`. Only Postgres and Qdrant run in Docker (~0.6 GB); the two models never share memory:
pass 1 answers with qwen3, then qwen3 is unloaded and pass 2 judges with gemma3. Costs $0, no network.
Needs: Docker, the e5 model in models/multilingual-e5-small/, Ollama serving on :11434.

    uv run python scripts/eval_full_stack.py --n 60 --seed 7 --judge --label-sheet
"""
import asyncio
import hashlib
import os
import secrets
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

PORTS = {"POSTGRES_PORT": 15437, "QDRANT_PORT": 16337}
QDRANT_URL = f"http://localhost:{PORTS['QDRANT_PORT']}"
DSN = f"postgresql://rag:rag@localhost:{PORTS['POSTGRES_PORT']}/rag"
COMPOSE = ["docker", "compose", "-p", "ragm5", "--profile", "ingest"]
ENV = {**os.environ, **{k: str(v) for k, v in PORTS.items()}}
GATEWAY_DIR = Path("..") / "llm-gateway"
GATEWAY_PORT = 18089
OLLAMA = "http://localhost:11434"
ANSWER_MODEL, JUDGE_MODEL = "qwen3:1.7b", "gemma3:4b"
# qwen3 spends tokens "thinking" before it answers, so the budget is larger than the mock's
ROUTES = f"""aliases:
  fast:
    chain:
      - {{ provider: ollama, model: "{ANSWER_MODEL}" }}
    max_tokens: 1024
    cache: false
    semantic_cache: false
    ttft_timeout_s: 120
  judge:
    chain:
      - {{ provider: ollama, model: "{JUDGE_MODEL}" }}
    max_tokens: 16
    cache: false
    semantic_cache: false
    ttft_timeout_s: 120
"""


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


def check_ollama() -> None:
    try:
        tags = httpx.get(f"{OLLAMA}/api/tags", timeout=3).json()["models"]
    except (httpx.HTTPError, KeyError):
        sys.exit("Ollama is not serving on :11434 (start it with `ollama serve`)")
    have = {m["name"] for m in tags}
    missing = {ANSWER_MODEL, JUDGE_MODEL} - have
    if missing:
        sys.exit(f"missing Ollama models: {sorted(missing)} (ollama pull <name>)")


def unload(model: str) -> None:
    """Free the model's RAM now (keep_alive 0) so the next model does not have to share the 8 GB with it."""
    try:
        httpx.post(f"{OLLAMA}/api/generate", json={"model": model, "keep_alive": 0}, timeout=60)
    except httpx.HTTPError:
        pass  # not loaded or Ollama busy: Ollama evicts it by itself when the next model needs the room


def index_kb() -> None:
    from kbgen.generator import generate_articles
    from kbgen.sheet import load_sheet
    from rag_ingest.runtime import build_components
    from ragcore.application.indexing import process_batch
    from ragcore.domain.contracts import KBChange

    components = build_components({"QDRANT_URL": QDRANT_URL, "DATABASE_URL": DSN,
                                   "MODEL_DIR": "models/multilingual-e5-small", "QDRANT_TIMEOUT_S": "60"})
    now = datetime.now(UTC)
    events = [
        KBChange(event_id=f"{a.doc_id}#v1", op="upsert", doc_id=a.doc_id, doc_version=1, title=a.title,
                 body_md=a.body_md, locale=a.locale, product=a.product, updated_at=now, ts_commit_ns=1)
        for a in generate_articles(load_sheet("kb/product_sheet.yaml"))
    ]
    process_batch(events, embedder=components.embedder, indexes=components.indexes,
                  versions=components.versions)


def start_gateway(work: Path) -> tuple[subprocess.Popen, str]:
    python = GATEWAY_DIR / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not python.exists():
        sys.exit("the sibling llm-gateway repo (with its .venv) is not available")
    key = "gw_rag-api_" + secrets.token_urlsafe(24).replace("-", "a").replace("_", "b")
    (work / "clients.yaml").write_text(
        "clients:\n  rag-api: { key_sha256: \"" + hashlib.sha256(key.encode()).hexdigest()
        + "\", rpm: 100000, budget_usd_per_day: 0, allowed_aliases: [fast, judge] }\n"
    )
    (work / "routes.yaml").write_text(ROUTES)
    env = {**os.environ, "GW_ENV": "dev", "GW_CLIENTS_FILE": str(work / "clients.yaml"),
           "GW_ROUTES_FILE": str(work / "routes.yaml"), "GW_CACHE_BACKEND": "off", "GW_EMBEDDER": "off",
           "GW_GUARDRAILS_MODE": "off", "GW_ACCESS_LOG": "false", "GW_OLLAMA_BASE_URL": f"{OLLAMA}/v1",
           "GW_RATE_LIMIT_BACKEND": "memory", "GW_BUDGET_BACKEND": "memory", "GW_RUN_BUDGET_USD": "0",
           "GW_OTEL_ENDPOINT": "http://127.0.0.1:9"}
    process = subprocess.Popen(
        [str(python.resolve()), "-m", "uvicorn", "llm_gateway.main:app", "--port", str(GATEWAY_PORT)],
        cwd=GATEWAY_DIR, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    wait_http(f"http://127.0.0.1:{GATEWAY_PORT}/healthz", 60)
    return process, key


def main() -> None:
    import argparse

    from rag_eval.full import CONFIGS, run_full, to_markdown

    parser = argparse.ArgumentParser(description="M5 evaluation with a local Ollama model")
    parser.add_argument("--n", type=int, default=60)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--configs", default=",".join(CONFIGS))
    parser.add_argument("--out", type=Path, default=Path("docs/results/m5"))
    parser.add_argument("--judge", action="store_true")
    parser.add_argument("--label-sheet", action="store_true")
    parser.add_argument("--keep", action="store_true", help="leave Qdrant/Postgres running afterwards")
    args = parser.parse_args()

    check_ollama()
    subprocess.run([*COMPOSE, "up", "-d", "--wait", "postgres", "qdrant"], check=True, env=ENV, timeout=600)
    gateway = None
    try:
        wait_http(f"{QDRANT_URL}/collections", 60)
        index_kb()
        with tempfile.TemporaryDirectory() as tmp:
            gateway, key = start_gateway(Path(tmp))
            env = {"QDRANT_URL": QDRANT_URL, "GATEWAY_URL": f"http://127.0.0.1:{GATEWAY_PORT}",
                   "GATEWAY_API_KEY": key, "GATEWAY_ALIAS": "fast", "JUDGE_ALIAS": "judge",
                   "MODEL_DIR": "models/multilingual-e5-small"}
            summaries = asyncio.run(run_full(env, n=args.n, seed=args.seed, configs=args.configs.split(","),
                                             out=args.out, judge=args.judge,
                                             make_label_sheet=args.label_sheet,
                                             between_passes=lambda: unload(ANSWER_MODEL)))
        print(to_markdown(summaries))
    finally:
        unload(JUDGE_MODEL)
        unload(ANSWER_MODEL)
        if gateway:
            gateway.terminate()
            gateway.wait(15)
        if not args.keep:
            subprocess.run([*COMPOSE, "down", "-v"], env=ENV, timeout=300)


if __name__ == "__main__":
    main()
