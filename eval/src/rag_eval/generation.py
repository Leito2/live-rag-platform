"""Generation evaluation: collect an answer from the event stream, score it, summarize (PLAN.md §6.2).

Every metric here is computed from the question's ground truth and the corpus, so it needs no judge model:
correctness (the expected figures are in the final text), abstention (precision, recall, F1), whether the
answer cites, citation precision, and figure hallucination (a number outside the ground-truth articles was
shown, even if the check retracted it afterwards). The judge-based metrics (faithfulness beyond figures,
relevance) live in ``rag_eval.judge``.
"""
import asyncio
import re
from collections import Counter, defaultdict
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, field

from kbgen.questions import Question
from rag_eval.runner import percentile
from ragcore.domain.contracts import AskRequest, SSEEvent, StreamEvent
from ragcore.domain.grounding import CITATION, figures, unsupported_claims


@dataclass
class Answer:
    qid: str
    text: str = ""  # what the user is left with (after a retract)
    streamed: str = ""  # everything that was streamed, retracted or not
    citations: list[dict] = field(default_factory=list)
    abstained: bool = False
    retracted: bool = False
    reason: str | None = None
    error: str | None = None
    ttft_ms: float | None = None
    total_ms: float | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    rewrites: int = 0


async def collect_answer(qid: str, events: AsyncIterator[StreamEvent]) -> Answer:
    answer = Answer(qid)
    async for event in events:
        data = event.data
        match event.name:
            case SSEEvent.TOKEN:
                answer.streamed += data["text"]
                answer.text += data["text"]
            case SSEEvent.RETRACT:
                answer.text, answer.retracted = data["text"], True
            case SSEEvent.CITATIONS:
                answer.citations = data["citations"]
            case SSEEvent.ERROR:
                answer.error = data["code"]
            case SSEEvent.DONE:
                answer.abstained, answer.reason = data["abstained"], data.get("reason")
                answer.ttft_ms, answer.total_ms = data.get("ttft_ms"), data.get("total_ms")
                answer.tokens_in, answer.tokens_out = data.get("tokens_in") or 0, data.get("tokens_out") or 0
                answer.rewrites = data.get("rewrites", 0)
    return answer


@dataclass(frozen=True)
class Score:
    correct: bool
    false_abstention: bool  # abstained on a question the KB answers
    missed_abstention: bool  # answered a question the KB does not cover
    answered: bool
    cited: bool  # an answer came with at least one citation
    citation_precision: float | None
    figure_hallucination: bool
    retracted: bool
    error: bool


def score(question: Question, answer: Answer, corpus: Mapping[str, str]) -> Score:
    answered = not answer.abstained and answer.error is None
    shown = figures(answer.text)
    if question.abstain:
        correct = answer.abstained and answer.error is None
    else:
        correct = answered and question.expected <= shown
    cited_docs = [c["doc_id"] for c in answer.citations]
    precision = None
    if answered and cited_docs and question.relevant:
        precision = sum(d in question.relevant for d in cited_docs) / len(cited_docs)
    evidence = [corpus[d] for d in question.relevant if d in corpus]
    hallucination = bool(answer.streamed) and not question.abstain and bool(
        unsupported_claims(answer.streamed, evidence)
    )
    return Score(
        correct=correct,
        false_abstention=answer.abstained and not question.abstain,
        missed_abstention=answered and question.abstain,
        answered=answered,
        cited=answered and bool(cited_docs),
        citation_precision=precision,
        figure_hallucination=hallucination,
        retracted=answer.retracted,
        error=answer.error is not None,
    )


def _rate(flags: list[bool]) -> float:
    return sum(flags) / len(flags) if flags else 0.0


def _stats(values: list[float]) -> dict[str, float]:
    if not values:
        return {"p50": 0.0, "p95": 0.0}
    return {"p50": percentile(values, 50), "p95": percentile(values, 95)}


_SINGLE = re.compile(r"\[\d+\]")
_GROUPED = re.compile(r"\[\d+(?:\s*[,;–-]\s*\d+)+\]")
_LABELLED = re.compile(r"[\[(](?:sources?|fuentes?|src)\s*\d+[^\])]*[\])]", re.I)
_ANY_BRACKET = re.compile(r"\[[^\]]*\]")


def citation_shape(text: str) -> dict[str, int]:
    """How an answer writes its citations, as counts: the text itself is never kept.

    ``single`` is the only form the agent counts as a citation (``[1]``). The others are the ways a model
    tends to cite instead: grouped (``[1, 2]``), labelled (``[Source 1]``), full-width or some other bracket.
    A run where ``single`` is 0 but the others are not shows a format problem, not missing citations."""
    return {
        "single": len(_SINGLE.findall(text)),
        "grouped": len(_GROUPED.findall(text)),
        "labelled": len(_LABELLED.findall(text)),
        "fullwidth": text.count("【"),
        "other_bracket": sum(not (_SINGLE.fullmatch(m) or _GROUPED.fullmatch(m) or _LABELLED.fullmatch(m))
                             for m in _ANY_BRACKET.findall(text)),
        "chars": len(text),
        "lines": text.count("\n") + 1 if text else 0,
    }


def _both_readings(text: str) -> set[str]:
    return figures(text) | figures(text, join_spaces=False)


def diagnose(question: Question, answer: Answer, corpus: Mapping[str, str]) -> dict:
    """Why one answer ended as it did: numbers and labels only, never the answer text.

    For a retraction by the figure check it lists the figures that the ground-truth articles do not state
    (``off_evidence``), and splits them in those that no article of the KB states (``off_corpus``: a real
    invention) and those that come from the question itself (``from_question``). A figure that is in the
    KB but not in the evidence, or only in the question, points at a check that is too strict."""
    evidence: set[str] = set()
    for doc_id in question.relevant:
        evidence |= _both_readings(corpus.get(doc_id, ""))
    everywhere: set[str] = set()
    for body in corpus.values():
        everywhere |= _both_readings(body)
    shown = figures(CITATION.sub("", answer.streamed))
    off = shown - evidence
    return {
        "qid": question.qid, "kind": question.kind, "abstain_expected": question.abstain,
        "abstained": answer.abstained, "retracted": answer.retracted, "reason": answer.reason,
        "error": answer.error, "rewrites": answer.rewrites,
        "cited_docs": len(answer.citations), "tokens_out": answer.tokens_out,
        "off_evidence": sorted(off), "off_corpus": sorted(off - everywhere),
        "from_question": sorted(off & figures(question.text)),
        "locale": question.locale, "shape": citation_shape(answer.streamed),
    }


def _reason_table(rows: list[tuple[Question, Answer, Score]]) -> dict:
    """How many answers ended in each abstention/retraction reason, in total and per question kind."""
    total: Counter[str] = Counter()
    by_kind: dict[str, Counter[str]] = defaultdict(Counter)
    for q, a, _ in rows:
        if a.reason:
            total[a.reason] += 1
            by_kind[q.kind][a.reason] += 1
    return {"total": dict(total), "by_kind": {kind: dict(c) for kind, c in by_kind.items()}}


def summarize(results: list[tuple[Question, Answer, Score]]) -> dict:
    rows = results
    answerable = [(q, a, s) for q, a, s in rows if not q.abstain]
    unanswerable = [(q, a, s) for q, a, s in rows if q.abstain]
    tp = sum(a.abstained and q.abstain for q, a, _ in rows)
    predicted = sum(a.abstained for _, a, _ in rows)
    precision = tp / predicted if predicted else 0.0
    recall = tp / len(unanswerable) if unanswerable else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    answered = [(q, a, s) for q, a, s in rows if s.answered]
    precisions = [s.citation_precision for _, _, s in rows if s.citation_precision is not None]
    by_kind: dict[str, list[bool]] = defaultdict(list)
    for q, _, s in rows:
        by_kind[q.kind].append(s.correct)
    return {
        "n": len(rows),
        "correct_rate": _rate([s.correct for _, _, s in rows]),
        "answerable_correct_rate": _rate([s.correct for _, _, s in answerable]),
        "false_abstention_rate": _rate([s.false_abstention for _, _, s in answerable]),
        "abstention": {"precision": precision, "recall": recall, "f1": f1},
        "cite_rate": _rate([s.cited for _, _, s in answered]),
        "citation_precision": sum(precisions) / len(precisions) if precisions else 0.0,
        "figure_hallucination_rate": _rate([s.figure_hallucination for _, _, s in answerable]),
        "retraction_rate": _rate([s.retracted for _, _, s in rows]),
        "error_rate": _rate([s.error for _, _, s in rows]),
        "ttft_ms": _stats([a.ttft_ms for _, a, _ in rows if a.ttft_ms is not None]),
        "total_ms": _stats([a.total_ms for _, a, _ in rows if a.total_ms is not None]),
        "tokens_out_mean": sum(a.tokens_out for _, a, _ in rows) / len(rows) if rows else 0.0,
        "rewrites_mean": sum(a.rewrites for _, a, _ in rows) / len(rows) if rows else 0.0,
        "by_kind": {kind: {"correct_rate": _rate(flags), "n": len(flags)} for kind, flags in by_kind.items()},
        "reasons": _reason_table(rows),
    }


async def run_generation(
    questions: list[Question],
    answer_for: Callable[[AskRequest], AsyncIterator[StreamEvent]],
    corpus: Mapping[str, str],
    *,
    pause_s: float = 0.0,
    before_each: Callable[[], None] | None = None,
    retries: int = 0,
    retry_pause_s: float = 0.0,
    on_done: Callable[[int, int, Answer], None] | None = None,
) -> list[tuple[Question, Answer, Score]]:
    """Ask every question in order (a local model cannot take them in parallel) and score the answers.

    ``pause_s`` waits between questions, outside the timed answer, so a free tier's quota refills.
    ``before_each`` runs before every question (a long run uses it to restart a crashed dependency). An
    exception inside one question is recorded as that answer's error: it must not lose the whole run.
    An answer that ends in an error is asked again up to ``retries`` times after ``retry_pause_s`` (a free
    tier says "unavailable" for a while when its token quota is spent); the last error is kept.
    ``on_done(i, total, answer)`` reports progress after each question."""
    results = []
    for i, q in enumerate(questions):
        if pause_s and i:
            await asyncio.sleep(pause_s)
        if before_each:
            before_each()
        for attempt in range(retries + 1):
            if attempt:
                await asyncio.sleep(retry_pause_s)
            try:
                answer = await collect_answer(q.qid, answer_for(AskRequest(question=q.text, locale=q.locale)))
            except Exception as exc:  # noqa: BLE001 - one broken question is a data point, not the end
                answer = Answer(q.qid, error=type(exc).__name__)
            if answer.error is None:
                break
        results.append((q, answer, score(q, answer, corpus)))
        if on_done:
            on_done(i + 1, len(questions), answer)
    return results
