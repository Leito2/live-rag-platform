"""CI retrieval gate (PLAN.md §6.4): lexical Recall@5 over the shipped KB must not fall >2 points.

Runs with no service and no model: the KB is generated from ``kb/product_sheet.yaml``, indexed through the
real indexing use case into an in-memory BM25 index, and scored on the generated questions. It guards the
things that can silently break retrieval offline: chunking, tokenization, the generator, the ground truth.
Dense and hybrid numbers need the real stack (``make eval-retrieval``).

``python -m rag_eval.gate``            check against ``eval/baseline.json`` (exit 1 on regression)
``python -m rag_eval.gate --update``   rewrite the baseline after an intentional change
"""
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from kbgen.generator import generate_articles
from kbgen.questions import Question, generate_questions
from kbgen.sheet import Sheet, load_sheet
from rag_eval.memory_index import LexicalMemoryIndex
from rag_eval.runner import Report, evaluate
from ragcore.application.indexing import process_batch
from ragcore.domain.contracts import KBChange
from ragcore.domain.search import SearchQuery

ROOT = Path(__file__).resolve().parents[3]
SHEET_PATH = ROOT / "kb" / "product_sheet.yaml"
BASELINE_PATH = ROOT / "eval" / "baseline.json"
TOLERANCE = 0.02
K = 5
METRIC = f"recall@{K}"


class _NoEmbedder:
    """The lexical index ignores vectors; nothing to compute."""

    dim = 1

    def embed_passages(self, texts):
        return [[0.0] for _ in texts]

    def embed_query(self, text):
        return [0.0]


class _NoVersions:
    def get_many(self, doc_ids):
        return {}

    def set_many(self, versions):
        pass


def build_lexical_index(sheet: Sheet) -> LexicalMemoryIndex:
    now = datetime(2026, 11, 7, tzinfo=UTC)
    events = [
        KBChange(event_id=f"{a.doc_id}#v1", op="upsert", doc_id=a.doc_id, doc_version=1, title=a.title,
                 body_md=a.body_md, locale=a.locale, product=a.product, updated_at=now, ts_commit_ns=1)
        for a in generate_articles(sheet)
    ]
    index = LexicalMemoryIndex()
    process_batch(events, embedder=_NoEmbedder(), indexes=[index], versions=_NoVersions())
    return index


def lexical_report(index: LexicalMemoryIndex, questions: list[Question]) -> Report:
    def search(question: Question):
        return index.search(SearchQuery(text=question.text, vector=[0.0], k=K, locale=question.locale))

    return evaluate(questions, search, k=K)


@dataclass(frozen=True)
class GateResult:
    passed: bool
    current: float
    baseline: float
    message: str


def check(current: float, baseline: float, tolerance: float = TOLERANCE) -> GateResult:
    drop = baseline - current
    passed = drop <= tolerance + 1e-9  # float noise: 0.81 - 0.79 is slightly above 0.02
    verdict = "ok" if passed else f"FAILED: dropped {drop * 100:.1f} points (limit {tolerance * 100:.0f})"
    message = f"lexical {METRIC} {current:.3f} vs baseline {baseline:.3f}: {verdict}"
    return GateResult(passed, current, baseline, message)


def main(argv: list[str]) -> int:
    sheet = load_sheet(SHEET_PATH)
    report = lexical_report(build_lexical_index(sheet), generate_questions(sheet))
    current = report.overall[METRIC]
    if "--update" in argv:
        BASELINE_PATH.write_text(json.dumps({"lexical": {METRIC: round(current, 4)}}, indent=2) + "\n")
        print(f"baseline updated: {METRIC} = {current:.4f}")
        return 0
    baseline = json.loads(BASELINE_PATH.read_text())["lexical"][METRIC]
    result = check(current, baseline)
    print(result.message)
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
