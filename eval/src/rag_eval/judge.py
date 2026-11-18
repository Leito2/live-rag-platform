"""LLM judge for faithfulness, and how much to trust it (PLAN.md §6.3).

The judge answers "is every claim of the answer supported by the sources?" with yes or no. Its verdicts
count for conclusions only if they agree with a human on a labelled sample: Cohen's kappa >= 0.6, a
threshold fixed before measuring. Below that, the judge gives signals, not results.

`make eval-full --label-sheet` writes docs/results/m5/to_label.csv and `--judge` writes judged.json; you fill
the human_label column (yes / no) and then:

    python -m rag_eval.judge kappa  to_label.csv  judged.json
"""
import csv
import json
import random
import re
import sys
from collections import Counter
from collections.abc import Sequence
from contextlib import aclosing
from pathlib import Path

from ragcore.domain.chat import ChatMessage
from ragcore.domain.grounding import CITATION
from ragcore.ports import ChatModel

JUDGE_KAPPA_MIN = 0.6
_CITATION = re.compile(r"\s*(?:" + CITATION.pattern + ")")
_SYSTEM = (
    "You are a strict fact checker. Given a question, numbered sources and an answer, reply 'yes' only if "
    "every claim in the answer is supported by the sources, otherwise 'no'. Reply with one word."
)


def cohen_kappa(a: Sequence[str], b: Sequence[str]) -> float:
    """Agreement between two raters beyond chance. 1 = perfect, 0 = chance, <0 = worse than chance."""
    if len(a) != len(b) or not a:
        raise ValueError("both raters must label the same non-empty sample")
    n = len(a)
    observed = sum(x == y for x, y in zip(a, b, strict=True)) / n
    counts_a, counts_b = Counter(a), Counter(b)
    expected = sum(counts_a[label] * counts_b[label] for label in counts_a.keys() | counts_b.keys()) / n**2
    if expected == 1.0:  # both raters used one single label: they agree on everything
        return 1.0
    return (observed - expected) / (1 - expected)


def kappa_verdict(kappa: float) -> str:
    return "counts" if kappa >= JUDGE_KAPPA_MIN else "signals only"


async def judge_answer(
    chat: ChatModel, question: str, sources: Sequence[str], answer: str, *, max_tokens: int = 8
) -> str | None:
    """'yes', 'no', or ``None`` when the reply cannot be read (never guessed).

    A reasoning model spends part of ``max_tokens`` thinking: it needs far more than the 8 of a plain model.
    """
    listed = "\n\n".join(f"[{n}] {text}" for n, text in enumerate(sources, start=1))
    # The [n] markers number the sources the model saw, not the cited subset listed here: they only confuse
    # the judge (a correct answer citing [4] looks wrong next to two sources). Citations are scored elsewhere.
    user = f"Question: {question}\n\nSources:\n{listed}\n\nAnswer: {_CITATION.sub('', answer)}"
    reply = ""
    async with aclosing(chat.stream([ChatMessage("system", _SYSTEM), ChatMessage("user", user)],
                                    max_tokens=max_tokens)) as stream:
        async for piece in stream:
            reply += piece.text
    words = reply.strip().lower().split()
    first = words[0].strip(".,!:;'\"") if words else ""
    return first if first in ("yes", "no") else None


COLUMNS = ["qid", "question", "answer", "sources", "human_label"]


def write_labeling_sheet(rows: Sequence[dict], path: Path, *, n: int = 60, seed: int = 7) -> None:
    """A random sample for a human to label, with an empty ``human_label`` column (yes / no)."""
    sample = random.Random(seed).sample(list(rows), min(n, len(rows)))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        for row in sample:
            writer.writerow({**{c: row[c] for c in COLUMNS if c != "human_label"}, "human_label": ""})


def read_labels(path: Path) -> dict[str, str]:
    labels = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            label = (row.get("human_label") or "").strip().lower()
            if label in ("yes", "no"):
                labels[row["qid"]] = label
    return labels


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[0] != "kappa":
        print(__doc__)
        return 2
    labels = read_labels(Path(argv[1]))
    judged = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
    shared = sorted(q for q in labels if judged.get(q) in ("yes", "no"))
    if len(shared) < 2:
        print(f"need at least 2 answers labelled by both the human and the judge, found {len(shared)}")
        return 1
    kappa = cohen_kappa([labels[q] for q in shared], [judged[q] for q in shared])
    verdict = kappa_verdict(kappa)
    print(f"n={len(shared)} kappa={kappa:.2f} (threshold {JUDGE_KAPPA_MIN}) -> the judge {verdict}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
