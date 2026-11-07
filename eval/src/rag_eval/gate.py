"""CI gate (PLAN.md §6.4): lexical Recall@5 and the pipeline shape must not regress by more than 2 points.

Runs with no service and no model: the KB is generated from ``kb/product_sheet.yaml``, indexed through the
real indexing use case into an in-memory BM25 index, and scored on the generated questions. It guards the
things that can silently break retrieval offline: chunking, tokenization, the generator, the ground truth.
A second part runs the whole agent with a deterministic extractive reader instead of an LLM and checks the
shape of the answers (they cite, unanswerable questions abstain, nothing errors) and the correctness the
pipeline reaches with a perfect-ish reader. Dense and hybrid numbers and real-model quality need the real
stack (``make eval-retrieval``, ``make eval-full``).

``python -m rag_eval.gate``            check against ``eval/baseline.json`` (exit 1 on regression)
``python -m rag_eval.gate --update``   rewrite the baseline after an intentional change
"""
import asyncio
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from kbgen.generator import generate_articles
from kbgen.questions import Question, generate_eval_questions, generate_questions, stratified_sample
from kbgen.sheet import Sheet, load_sheet
from rag_eval.extractive import ExtractiveChat
from rag_eval.generation import run_generation, summarize
from rag_eval.memory_index import LexicalMemoryIndex
from rag_eval.runner import Report, evaluate
from ragcore.application.agent import AgentConfig, ask_agent
from ragcore.application.indexing import process_batch
from ragcore.domain.contracts import KBChange
from ragcore.domain.search import SearchQuery

SAMPLE_SIZE, SAMPLE_SEED = 60, 7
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


def check(
    current: float, baseline: float, tolerance: float = TOLERANCE, name: str = "lexical recall@5"
) -> GateResult:
    drop = baseline - current
    passed = drop <= tolerance + 1e-9  # float noise: 0.81 - 0.79 is slightly above 0.02
    verdict = "ok" if passed else f"FAILED: dropped {drop * 100:.1f} points (limit {tolerance * 100:.0f})"
    message = f"{name} {current:.3f} vs baseline {baseline:.3f}: {verdict}"
    return GateResult(passed, current, baseline, message)


def extractive_summary(sheet: Sheet, n: int = SAMPLE_SIZE, seed: int = SAMPLE_SEED) -> dict:
    """The whole agent over a stratified sample, with the extractive reader as the model."""
    index = build_lexical_index(sheet)
    corpus = {a.doc_id: a.body_md for a in generate_articles(sheet)}
    questions = stratified_sample(generate_eval_questions(sheet), n, seed)
    chat = ExtractiveChat()

    def answer_for(request):
        return ask_agent(request, embedder=_NoEmbedder(), index=index, chat=chat, config=AgentConfig())

    return summarize(asyncio.run(run_generation(questions, answer_for, corpus)))


def main(argv: list[str]) -> int:
    sheet = load_sheet(SHEET_PATH)
    report = lexical_report(build_lexical_index(sheet), generate_questions(sheet))
    current = report.overall[METRIC]
    shape = extractive_summary(sheet)
    if "--update" in argv:
        correctness = round(shape["answerable_correct_rate"], 4)
        baseline = {
            "lexical": {METRIC: round(current, 4)},
            "extractive": {"answerable_correct_rate": correctness},
        }
        BASELINE_PATH.write_text(json.dumps(baseline, indent=2) + "\n")
        print(f"baseline updated: {METRIC} = {current:.4f}, extractive correctness = {correctness}")
        return 0
    baseline = json.loads(BASELINE_PATH.read_text())
    results = [check(current, baseline["lexical"][METRIC]),
               check(shape["answerable_correct_rate"], baseline["extractive"]["answerable_correct_rate"],
                     name="extractive answerable correctness")]
    for result in results:
        print(result.message)
    broken = [name for name, ok in shape_invariants(shape).items() if not ok]
    if broken:
        print("pipeline shape broken: " + ", ".join(broken))
    return 0 if all(r.passed for r in results) and not broken else 1


def shape_invariants(summary: dict) -> dict[str, bool]:
    """What must hold whatever the model is: answers cite, nothing errors, abstention fires."""
    return {
        "every answer cites": summary["cite_rate"] == 1.0,
        "no errors": summary["error_rate"] == 0.0,
        "unanswerable questions can abstain": summary["abstention"]["recall"] > 0.0,
    }


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
