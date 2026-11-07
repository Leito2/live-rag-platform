"""Seam 2 (M3): the evaluation runner scores any search function against the questions' ground truth."""
from datetime import UTC, datetime

import pytest

from kbgen.questions import Question
from rag_eval.runner import evaluate
from ragcore.domain.chunks import Chunk
from ragcore.domain.search import SearchHit

NOW = datetime(2026, 11, 7, tzinfo=UTC)


def q(qid, kind, relevant, locale="es"):
    return Question(qid, f"text {qid}", locale, kind, "p", None, None, frozenset(relevant))


def hits(*doc_ids):
    return [SearchHit(Chunk(d, 0, 1, "T", "x", "es", "p", NOW), 1.0) for d in doc_ids]


QUESTIONS = [q("q1", "simple", {"a"}), q("q2", "simple", {"b", "c"}), q("q3", "exact_term", {"d"})]


def test_a_perfect_search_scores_one_everywhere():
    answers = {"text q1": ["a"], "text q2": ["b", "c"], "text q3": ["d"]}

    report = evaluate(QUESTIONS, lambda question: hits(*answers[question.text]), k=5)

    assert report.overall["recall@5"] == 1.0
    assert report.overall["mrr"] == 1.0
    assert report.by_kind["exact_term"]["recall@5"] == 1.0


def test_scores_are_averaged_per_question_and_split_by_kind():
    answers = {"text q1": ["a"], "text q2": ["x", "b"], "text q3": ["x"]}

    report = evaluate(QUESTIONS, lambda question: hits(*answers[question.text]), k=5)

    assert report.overall["recall@5"] == pytest.approx((1.0 + 0.5 + 0.0) / 3)
    assert report.by_kind["simple"]["recall@5"] == pytest.approx(0.75)
    assert report.by_kind["exact_term"]["recall@5"] == 0.0
    assert report.by_kind["simple"]["hit@5"] == 1.0
    assert report.overall["mrr"] == pytest.approx((1.0 + 0.5 + 0.0) / 3)


def test_latency_percentiles_come_from_the_time_each_search_took():
    ticks = iter([0.0, 0.1, 1.0, 1.2, 2.0, 2.5])

    report = evaluate(QUESTIONS, lambda question: hits("a"), k=5, clock=lambda: next(ticks))

    assert report.latency_ms["p50"] == pytest.approx(200.0)
    assert report.latency_ms["p95"] == pytest.approx(500.0)


def test_the_report_is_plain_json_data():
    report = evaluate(QUESTIONS, lambda question: hits("a"), k=5)

    data = report.to_dict()

    assert set(data) == {"n", "overall", "by_kind", "latency_ms"}
    assert data["n"] == 3
