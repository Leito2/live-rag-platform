"""Final test against a deployed API (Hugging Face Space or Cloud Run): the same question set, over HTTP.

    SPACE_URL=https://<user>-<space>.hf.space HF_TOKEN=hf_... python scripts/final_test_remote.py

The first request is timed on its own (cold start: a sleeping Space has to wake up), then the stratified
sample runs one question at a time. Numbers only go to ``docs/results/m8/remote.json``: never answer text.
``HF_TOKEN`` (a read token, needed by a private Space) and the URL come from the environment, never printed.
"""
import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import httpx

from kbgen.generator import generate_articles
from kbgen.questions import generate_eval_questions, stratified_sample
from kbgen.sheet import load_sheet
from rag_eval.generation import run_generation, summarize
from rag_eval.remote import ask_remote


def cold_start_seconds(url: str, token: str | None, wait_s: float) -> float:
    """Wall seconds until ``/healthz`` answers: a sleeping Space takes minutes, a warm one milliseconds."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    started = time.monotonic()
    while time.monotonic() - started < wait_s:
        try:
            if httpx.get(f"{url}/healthz", headers=headers, timeout=15).status_code == 200:
                return round(time.monotonic() - started, 1)
        except httpx.HTTPError:
            pass
        time.sleep(5)
    sys.exit("the API did not answer in time")


def progress(i: int, total: int, answer) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {i}/{total} error={answer.error}", flush=True)


async def run(url: str, token: str | None, args: argparse.Namespace) -> dict:
    sheet = load_sheet("kb/product_sheet.yaml")
    corpus = {a.doc_id: a.body_md for a in generate_articles(sheet)}
    questions = stratified_sample(generate_eval_questions(sheet), args.n, args.seed)
    results = await run_generation(
        questions, lambda request: ask_remote(url, request, token=token), corpus, pause_s=args.pause,
        retries=args.retries, retry_pause_s=args.retry_pause,
        on_done=progress)
    return summarize(results)


def main() -> None:
    parser = argparse.ArgumentParser(description="final test over HTTP")
    parser.add_argument("--n", type=int, default=30)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--pause", type=float, default=30, help="seconds between questions (free-tier quota)")
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--retry-pause", type=float, default=60)
    parser.add_argument("--wait", type=float, default=600, help="seconds to wait for a sleeping Space")
    parser.add_argument("--out", type=Path, default=Path("docs/results/m8/remote.json"))
    args = parser.parse_args()
    from envfile import load_env_file  # scripts/ is on sys.path when run as a script

    load_env_file()
    url = (os.environ.get("SPACE_URL") or os.environ.get("API_URL") or "").rstrip("/")
    if not url:
        sys.exit("set SPACE_URL (or API_URL) in the environment or in .env.space")
    token = os.environ.get("HF_TOKEN") or None
    if token and not url.split("//")[-1].split("/")[0].endswith((".hf.space", "huggingface.co")):
        token = None  # the Hugging Face token goes to Hugging Face hosts only, never to another server
    cold = cold_start_seconds(url, token, args.wait)
    summary = asyncio.run(run(url, token, args))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"cold_start_s": cold, "summary": summary}, indent=2), encoding="utf-8")
    keys = ("n", "answerable_correct_rate", "error_rate", "ttft_ms")
    print(json.dumps({"cold_start_s": cold, **{k: summary[k] for k in keys}}, indent=2))


if __name__ == "__main__":
    main()
