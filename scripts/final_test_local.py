"""M8 (local rehearsal of the final test): the agent on the real stack, free-tier model, via the gateway.

Same system as the Cloud Run final test minus Cloud Run: Postgres + Qdrant in Docker (project `ragm5`), the
e5 model on the host, the sibling `../llm-gateway` with alias `fast` = Groq gpt-oss-20b, then gpt-oss-120b
(own quota per model) when the first one is spent. Gemma 4 on Google was tried and dropped: it leaks its
reasoning into the answer and stalls the stream. The gateway reads the provider keys from ITS OWN `.env`:
this script never opens, copies or prints them, and the Anthropic key is never used (ADR-0004: $0).
Questions run one at a time with a pause between them, so the per-minute limits are respected.
Numbers only: `docs/results/m8/` gets `summary.json` and `gateway.json`.
"""
import argparse
import asyncio
import json
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

import eval_full_stack as base  # same folder: the compose project, KB indexing and gateway launcher
import httpx

ROUTES = """aliases:
  fast:
    chain:
      - { provider: groq, model: "openai/gpt-oss-20b" }
      - { provider: groq, model: "openai/gpt-oss-120b" }
    max_tokens: 1024
    cache: false
    semantic_cache: false
    ttft_timeout_s: 60
    allow_degraded: false
  judge:                        # unused: the shared client file names it, so the gateway needs it
    chain:
      - { provider: ollama, model: "gemma3:4b" }
    max_tokens: 16
    cache: false
    semantic_cache: false
"""
INTERESTING = ("gw_requests_total", "gw_fallbacks_total", "gw_tokens_total", "gw_cost_usd_total")


def ensure_qdrant() -> None:
    """Qdrant died once mid-run (the container has a 300 MB limit): start it again, a no-op when it is up."""
    subprocess.run([*base.COMPOSE, "start", "qdrant"], env=base.ENV, capture_output=True, timeout=120)


def preflight(url: str, key: str) -> None:
    """One tiny request before the long run: a spent daily quota (HTTP 429 upstream) would waste hours."""
    body = {"model": "fast", "stream": False, "messages": [{"role": "user", "content": "ok"}]}
    reply = httpx.post(f"{url}/v1/chat/completions", headers={"Authorization": f"Bearer {key}"}, json=body,
                       timeout=90)
    if reply.status_code != 200:
        raise SystemExit(f"preflight failed ({reply.status_code}): the free-tier quota is probably spent, "
                         "retry after it resets (about 24 h after the heavy use)")


def progress(i: int, total: int, answer) -> None:
    """One line per finished question (numbers only), so a long run can be watched."""
    print(f"[{time.strftime('%H:%M:%S')}] {i}/{total} error={answer.error}", flush=True)


def gateway_numbers(url: str, admin_key: str) -> dict:
    """Request, fallback, token and cost counters per label set: numbers only."""
    text = httpx.get(f"{url}/metrics", headers={"Authorization": f"Bearer {admin_key}"}, timeout=10).text
    out: dict[str, dict[str, float]] = {name: {} for name in INTERESTING}
    for line in text.splitlines():
        name = line.split("{")[0].split(" ")[0]
        if name in out:
            labels, value = line.rsplit(" ", 1)
            out[name][labels[len(name):] or "total"] = float(value)
    return out


def main() -> None:
    import hashlib
    import os
    import sys

    from rag_eval.full import run_full, to_markdown

    parser = argparse.ArgumentParser(description="M8 local rehearsal with a free-tier model")
    parser.add_argument("--n", type=int, default=30)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--configs", default="agent")
    parser.add_argument("--pause", type=float, default=30, help="seconds between questions (free-tier quota)")
    parser.add_argument("--retries", type=int, default=2, help="re-ask a question that ended in an error")
    parser.add_argument("--retry-pause", type=float, default=60, help="seconds before re-asking")
    parser.add_argument("--out", type=Path, default=Path("docs/results/m8"))
    parser.add_argument("--label-sheet", action="store_true",
                        help="also write to_label.csv (git-ignored) for rejudge.py")
    args = parser.parse_args()

    base.ROUTES = ROUTES
    admin_key = secrets.token_urlsafe(24)
    subprocess.run([*base.COMPOSE, "up", "-d", "--wait", "postgres", "qdrant"], check=True, env=base.ENV,
                   timeout=600)
    gateway = None
    try:
        base.wait_http(f"{base.QDRANT_URL}/collections", 60)
        base.index_kb()
        with tempfile.TemporaryDirectory() as tmp:
            # The real provider keys come from the gateway's own .env (its working directory); only the
            # client file, routes and the admin key are ours. Nothing secret is written to this repo.
            os.environ["GW_ADMIN_KEY_SHA256"] = hashlib.sha256(admin_key.encode()).hexdigest()
            gateway, key = base.start_gateway(Path(tmp))
            url = f"http://127.0.0.1:{base.GATEWAY_PORT}"
            env = {"QDRANT_URL": base.QDRANT_URL, "GATEWAY_URL": url, "GATEWAY_API_KEY": key,
                   "GATEWAY_ALIAS": "fast", "MODEL_DIR": "models/multilingual-e5-small"}
            preflight(url, key)
            started = time.monotonic()
            summaries = asyncio.run(run_full(env, n=args.n, seed=args.seed, configs=args.configs.split(","),
                                             out=args.out, pause_s=args.pause,
                                             make_label_sheet=args.label_sheet,
                                             before_each=ensure_qdrant, retries=args.retries,
                                             retry_pause_s=args.retry_pause, on_done=progress))
            wall = time.monotonic() - started
            numbers = {"wall_seconds": round(wall), "gateway": gateway_numbers(url, admin_key)}
            (args.out / "gateway.json").write_text(json.dumps(numbers, indent=2), encoding="utf-8")
        print(to_markdown(summaries))
        print(f"wall time {wall / 60:.0f} min", file=sys.stderr)
    finally:
        if gateway:
            gateway.terminate()
            gateway.wait(15)
        subprocess.run([*base.COMPOSE, "down", "-v"], env=base.ENV, timeout=300)


if __name__ == "__main__":
    main()
