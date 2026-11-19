"""Re-judge the labelled answers with another model (a reasoning model from Groq's free tier) and compare.

    uv run python scripts/rejudge.py --model openai/gpt-oss-120b

Reads `to_label.csv` (answers and their cited sources, from `make eval-full`) and asks the same yes/no
question as `rag_eval.judge`, through the sibling llm-gateway (alias `judge`). The provider key stays in
the gateway's own `.env`: this script never opens or prints it. Prints numbers only (verdict counts,
agreement, kappa).
"""
import argparse
import asyncio
import csv
import json
import sys
import tempfile
import time
from pathlib import Path

import eval_full_stack as base  # same folder: gateway launcher

from rag_eval.judge import JUDGE_KAPPA_MIN, cohen_kappa, judge_answer, read_labels
from ragcore.adapters.gateway_chat import GatewayChatModel
from ragcore.domain.chat import ChatError

ROUTES = """aliases:
  fast:                         # unused: the shared client file names it, so the gateway needs it
    chain:
      - { provider: groq, model: "openai/gpt-oss-20b" }
    max_tokens: 64
    cache: false
    semantic_cache: false
  judge:
    chain:
      - { provider: groq, model: "%s" }
    max_tokens: 1024
    cache: false
    semantic_cache: false
    ttft_timeout_s: 90
    allow_degraded: false
"""


async def rejudge(url: str, key: str, rows: list[dict], *, pause: float, retries: int, max_tokens: int):
    chat = GatewayChatModel(url, key, "judge")
    verdicts: dict[str, str | None] = {}
    try:
        for i, row in enumerate(rows, start=1):
            sources = [s for s in row["sources"].split(" || ") if s]
            verdict = None
            for attempt in range(retries + 1):
                try:
                    verdict = await judge_answer(
                        chat, row["question"], sources, row["answer"], max_tokens=max_tokens
                    )
                except ChatError as error:
                    print(f"  retry {attempt + 1}: {error}", flush=True)
                if verdict is not None:
                    break
                await asyncio.sleep(pause * 2)
            verdicts[row["qid"]] = verdict
            print(f"[{time.strftime('%H:%M:%S')}] {i}/{len(rows)} verdict={verdict}", flush=True)
            await asyncio.sleep(pause)
    finally:
        await chat.aclose()
    return verdicts


def report(labels: dict[str, str], verdicts: dict[str, str | None]) -> dict:
    shared = sorted(q for q in labels if verdicts.get(q) in ("yes", "no"))
    a, b = [labels[q] for q in shared], [verdicts[q] for q in shared]
    agree = sum(x == y for x, y in zip(a, b, strict=True))
    if not labels:  # new answers nobody labelled: the judge's own verdict counts are the result
        verdict_counts = [v for v in verdicts.values() if v in ("yes", "no")]
        return {"n": len(verdict_counts), "unreadable": sum(v is None for v in verdicts.values()),
                "judge_yes": verdict_counts.count("yes"), "judge_no": verdict_counts.count("no")}
    out = {
        "n": len(shared),
        "unreadable": sum(v is None for v in verdicts.values()),
        "judge_yes": b.count("yes"),
        "judge_no": b.count("no"),
        "agreement": agree,
        "kappa": round(cohen_kappa(a, b), 2),
        "threshold": JUDGE_KAPPA_MIN,
        # when the judge says "no": how often the labels agree (precision of "no"), and how many labelled "no"
        # it catches (recall of "no")
        "no_precision": f"{sum(x == 'no' and y == 'no' for x, y in zip(a, b, strict=True))}/{b.count('no')}",
        "no_recall": f"{sum(x == 'no' and y == 'no' for x, y in zip(a, b, strict=True))}/{a.count('no')}",
    }
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="re-judge the labelled answers with another model")
    parser.add_argument("--model", default="openai/gpt-oss-120b")
    parser.add_argument("--labels", type=Path, default=Path("docs/results/m5/to_label.csv"))
    parser.add_argument("--out", type=Path, default=Path("docs/results/m5/judged.gpt-oss-120b.json"))
    parser.add_argument("--pause", type=float, default=12, help="seconds between calls (free-tier TPM)")
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--max-tokens", type=int, default=512)
    args = parser.parse_args()

    with args.labels.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    labels = read_labels(args.labels)
    base.ROUTES = ROUTES % args.model
    with tempfile.TemporaryDirectory() as tmp:
        gateway, key = base.start_gateway(Path(tmp))
        try:
            url = f"http://127.0.0.1:{base.GATEWAY_PORT}"
            verdicts = asyncio.run(
                rejudge(url, key, rows, pause=args.pause, retries=args.retries, max_tokens=args.max_tokens)
            )
        finally:
            gateway.terminate()
            gateway.wait(15)
    args.out.write_text(json.dumps(verdicts, indent=2), encoding="utf-8")
    print(json.dumps(report(labels, verdicts), indent=2))


if __name__ == "__main__":
    sys.exit(main())
