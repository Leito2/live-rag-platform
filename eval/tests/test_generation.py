"""Seam 4 (M5): turning a stream of answer events into scores (PLAN.md §6.2). No model, no services."""
import pytest

from kbgen.questions import Question
from rag_eval.generation import citation_shape, collect_answer, diagnose, run_generation, score, summarize
from ragcore.domain.contracts import SSEEvent, StreamEvent

pytestmark = pytest.mark.anyio

CORPUS = {
    "limit-faq": "El límite diario de transferencias es USD 5.000.",
    "fee-faq": "La comisión internacional es 2%.",
    "other-faq": "Otro dato: 77 días.",
}


def question(kind="simple", relevant=("limit-faq",), expected=("5000",), abstain=False, qid="q"):
    return Question(qid, "¿?", "es", kind, "p", None, None, frozenset(relevant), frozenset(expected), abstain)


def stream(*events):
    async def gen():
        for name, data in events:
            yield StreamEvent(name, data)

    return gen()


def done(**kw):
    return (SSEEvent.DONE, {"abstained": False, "reason": None, "ttft_ms": 100.0, "total_ms": 300.0,
                            "tokens_in": 50, "tokens_out": 10, "rewrites": 0, **kw})


def cited(*doc_ids):
    return (SSEEvent.CITATIONS, {"citations": [{"n": i, "doc_id": d} for i, d in enumerate(doc_ids, 1)]})


async def answer(*events, q=None):
    return await collect_answer((q or question()).qid, stream(*events))


async def test_collecting_joins_tokens_and_reads_citations_and_the_done_metrics():
    a = await answer((SSEEvent.TOKEN, {"text": "Son USD "}), (SSEEvent.TOKEN, {"text": "5.000 [1]."}),
                     cited("limit-faq"), done())

    assert a.text == a.streamed == "Son USD 5.000 [1]."
    assert [c["doc_id"] for c in a.citations] == ["limit-faq"]
    assert (a.ttft_ms, a.total_ms, a.tokens_out, a.abstained, a.retracted) == (100.0, 300.0, 10, False, False)


async def test_a_retract_replaces_the_final_text_but_keeps_what_was_streamed():
    a = await answer((SSEEvent.TOKEN, {"text": "USD 8.000 [1]."}),
                     (SSEEvent.RETRACT, {"text": "No sé.", "reason": "ungrounded"}), cited(),
                     done(abstained=True, reason="ungrounded"))

    assert a.text == "No sé." and a.streamed == "USD 8.000 [1]."
    assert a.retracted and a.abstained and a.reason == "ungrounded"


async def test_an_error_event_is_recorded_and_the_stream_has_no_done():
    a = await answer((SSEEvent.TOKEN, {"text": "x"}), (SSEEvent.ERROR, {"code": "provider_unavailable"}))

    assert a.error == "provider_unavailable" and a.ttft_ms is None


async def test_a_correct_cited_answer_scores_as_correct_with_full_citation_precision():
    a = await answer((SSEEvent.TOKEN, {"text": "USD 5,000 [1]."}), cited("limit-faq"), done())

    s = score(question(), a, CORPUS)

    assert s.correct and not s.false_abstention and s.cited and s.citation_precision == 1.0
    assert not s.figure_hallucination


async def test_all_expected_figures_are_needed_for_a_multi_hop_answer():
    q = question("multi_hop", ("limit-faq", "fee-faq"), ("5000", "2"))
    only_one = await answer((SSEEvent.TOKEN, {"text": "USD 5.000 [1]."}), cited("limit-faq"), done(), q=q)
    both = await answer((SSEEvent.TOKEN, {"text": "USD 5.000 [1] y 2% [2]."}), cited("limit-faq", "fee-faq"),
                        done(), q=q)

    assert not score(q, only_one, CORPUS).correct
    assert score(q, both, CORPUS).correct


async def test_abstaining_on_an_answerable_question_is_a_false_abstention():
    a = await answer((SSEEvent.TOKEN, {"text": "No sé."}), cited(), done(abstained=True, reason="x"))

    s = score(question(), a, CORPUS)

    assert s.false_abstention and not s.correct


async def test_abstaining_on_an_unanswerable_question_is_correct_and_answering_is_a_miss():
    q = question("no_answer", (), (), abstain=True)
    abstained = await answer((SSEEvent.TOKEN, {"text": "No sé."}), cited(), done(abstained=True), q=q)
    answered = await answer((SSEEvent.TOKEN, {"text": "USD 5.000 [1]."}), cited("limit-faq"), done(), q=q)

    assert score(q, abstained, CORPUS).correct
    s = score(q, answered, CORPUS)
    assert s.missed_abstention and not s.correct


async def test_citing_a_document_outside_the_ground_truth_lowers_citation_precision():
    text = (SSEEvent.TOKEN, {"text": "USD 5.000 [1] [2]."})
    a = await answer(text, cited("limit-faq", "other-faq"), done())

    assert score(question(), a, CORPUS).citation_precision == 0.5


async def test_a_figure_outside_the_ground_truth_articles_counts_as_a_hallucination_even_if_retracted():
    a = await answer((SSEEvent.TOKEN, {"text": "USD 8.000 [1]."}),
                     (SSEEvent.RETRACT, {"text": "No sé.", "reason": "ungrounded"}), cited(),
                     done(abstained=True, reason="ungrounded"))

    s = score(question(), a, CORPUS)

    assert s.figure_hallucination and s.retracted and s.false_abstention


async def test_the_summary_aggregates_correctness_abstention_and_latency():
    ok = question(qid="a")
    na = question("no_answer", (), (), abstain=True, qid="b")
    miss = question("no_answer", (), (), abstain=True, qid="c")
    answers = [
        (ok, await answer((SSEEvent.TOKEN, {"text": "USD 5.000 [1]."}), cited("limit-faq"),
                          done(ttft_ms=100.0, total_ms=200.0), q=ok)),
        (na, await answer((SSEEvent.TOKEN, {"text": "No sé."}), cited(),
                          done(abstained=True, ttft_ms=300.0, total_ms=400.0), q=na)),
        (miss, await answer((SSEEvent.TOKEN, {"text": "USD 5.000 [1]."}), cited("limit-faq"),
                            done(ttft_ms=500.0, total_ms=600.0), q=miss)),
    ]

    summary = summarize([(q, a, score(q, a, CORPUS)) for q, a in answers])

    assert summary["n"] == 3
    assert summary["correct_rate"] == pytest.approx(2 / 3)
    assert summary["answerable_correct_rate"] == 1.0
    # abstention: positives = 2 unanswerable; predicted abstain = 1 (and it was right)
    assert summary["abstention"] == {"precision": 1.0, "recall": 0.5, "f1": pytest.approx(2 / 3)}
    assert summary["cite_rate"] == 1.0
    assert summary["ttft_ms"]["p50"] == 300.0 and summary["total_ms"]["p95"] == 600.0
    assert summary["by_kind"]["no_answer"]["correct_rate"] == 0.5


async def test_the_summary_counts_abstentions_by_reason_and_by_question_kind():
    ok, bad = question(qid="a"), question("multi_hop", qid="b")
    none = question("no_answer", (), (), True, "c")
    answers = [
        (ok, await answer(cited(), done(abstained=True, reason="ungrounded"), q=ok)),
        (bad, await answer(cited(), done(abstained=True, reason="ungrounded"), q=bad)),
        (none, await answer(cited(), done(abstained=True, reason="no_relevant_sources"), q=none)),
    ]

    reasons = summarize([(q, a, score(q, a, CORPUS)) for q, a in answers])["reasons"]

    assert reasons["total"] == {"ungrounded": 2, "no_relevant_sources": 1}
    assert reasons["by_kind"]["multi_hop"] == {"ungrounded": 1}


async def test_the_diagnosis_tells_an_invented_figure_from_one_the_question_or_the_kb_already_has():
    q = Question("q", "¿Y si son 77 días?", "es", "simple", "p", None, None, frozenset({"limit-faq"}),
                 frozenset({"5000"}), False)
    a = await answer((SSEEvent.TOKEN, {"text": "USD 5.000 [1], 77 días [2], 2% y 9999."}),
                     (SSEEvent.RETRACT, {"text": "No sé.", "reason": "ungrounded"}), cited(),
                     done(abstained=True, reason="ungrounded"), q=q)

    d = diagnose(q, a, CORPUS)

    assert d["off_evidence"] == ["2", "77", "9999"]  # the citation markers [1] [2] are not figures
    assert d["off_corpus"] == ["9999"]  # 77 is in another article, 2 in the fee article
    assert d["from_question"] == ["77"]
    assert d["reason"] == "ungrounded" and "text" not in d


def test_the_citation_shape_counts_each_way_a_model_cites_without_keeping_the_text():
    shape = citation_shape("Fee is 2% [1]. Limit 5 [2, 3] and [Source 4]. See 【5】 or [x].")

    assert shape == {"single": 1, "grouped": 1, "labelled": 1, "fullwidth": 1, "other_bracket": 1,
                     "chars": 61, "lines": 1}


async def test_the_pause_goes_between_questions_not_before_the_first_or_inside_the_answer(monkeypatch):
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr("rag_eval.generation.asyncio.sleep", fake_sleep)
    questions = [question(qid="a"), question(qid="b"), question(qid="c")]

    results = await run_generation(questions, lambda request: stream(cited("limit-faq"), done()), CORPUS,
                                   pause_s=7)

    assert len(results) == 3 and sleeps == [7, 7]


async def test_one_question_that_raises_is_an_error_and_the_run_goes_on():
    calls = []

    def answer_for(request):
        if request.question == "boom":
            raise ConnectionError("index went away")
        return stream(cited("limit-faq"), done())

    questions = [question(qid="a"), Question("b", "boom", "es", "simple", "p", None, None,
                                              frozenset({"limit-faq"}), frozenset({"5000"}), False),
                 question(qid="c")]

    results = await run_generation(questions, answer_for, CORPUS, before_each=lambda: calls.append(1))

    assert [a.error for _, a, _ in results] == [None, "ConnectionError", None] and len(calls) == 3


async def test_a_question_that_ends_in_an_error_event_is_asked_again_after_a_pause(monkeypatch):
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr("rag_eval.generation.asyncio.sleep", fake_sleep)
    attempts = []

    def answer_for(request):
        attempts.append(1)
        if len(attempts) < 3:
            return stream((SSEEvent.ERROR, {"code": "all_providers_unavailable"}))
        return stream(cited("limit-faq"), done())

    results = await run_generation([question()], answer_for, CORPUS, retries=3, retry_pause_s=60)

    assert len(attempts) == 3 and sleeps == [60, 60] and results[0][1].error is None


async def test_the_retries_are_limited_and_the_last_error_is_kept(monkeypatch):
    async def fake_sleep(seconds):
        pass

    monkeypatch.setattr("rag_eval.generation.asyncio.sleep", fake_sleep)
    attempts = []

    def answer_for(request):
        attempts.append(1)
        return stream((SSEEvent.ERROR, {"code": "all_providers_unavailable"}))

    results = await run_generation([question()], answer_for, CORPUS, retries=2, retry_pause_s=1)

    assert len(attempts) == 3 and results[0][1].error == "all_providers_unavailable"


async def test_the_progress_callback_sees_every_question_with_its_final_error():
    seen = []

    def answer_for(request):
        return stream(cited("limit-faq"), done())

    await run_generation([question(qid="a"), question(qid="b")], answer_for, CORPUS,
                         on_done=lambda i, total, answer: seen.append((i, total, answer.error)))

    assert seen == [(1, 2, None), (2, 2, None)]
