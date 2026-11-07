"""Seam 6 (M3): retrieval questions with ground truth, generated from the same sheet as the articles."""
import re
from collections import Counter
from pathlib import Path

from kbgen.generator import generate_articles
from kbgen.questions import generate_questions
from kbgen.render import figure
from kbgen.sheet import load_sheet

SHEET = load_sheet(Path(__file__).resolve().parents[1] / "product_sheet.yaml")
ARTICLES = {a.doc_id: a for a in generate_articles(SHEET)}
QUESTIONS = generate_questions(SHEET)


def test_generation_is_deterministic():
    assert generate_questions(SHEET) == QUESTIONS


def test_every_fact_is_asked_in_each_locale_and_kind():
    counts = Counter((q.kind, q.locale) for q in QUESTIONS)
    facts = sum(len(p.facts) for p in SHEET.products.values())
    for locale in ("es", "en"):
        assert counts[("simple", locale)] == facts
        assert counts[("paraphrase", locale)] == facts
        assert counts[("exact_term", locale)] > 0


def test_ground_truth_points_at_existing_articles_in_the_questions_locale():
    for q in QUESTIONS:
        assert q.relevant, q
        for doc_id in q.relevant:
            assert doc_id in ARTICLES, (q.qid, doc_id)
            assert ARTICLES[doc_id].locale == q.locale
            assert ARTICLES[doc_id].product == q.product


def test_relevant_articles_of_a_fact_question_state_the_answer():
    for q in (q for q in QUESTIONS if q.kind in ("simple", "paraphrase")):
        fact = SHEET.products[q.product].facts[q.fact]
        answer = figure(fact, q.locale)
        for doc_id in q.relevant:
            assert answer in ARTICLES[doc_id].body_md, (q.qid, doc_id)


def test_every_article_that_states_an_exact_term_is_relevant():
    for q in (q for q in QUESTIONS if q.kind == "exact_term"):
        pattern = re.compile(rf"(?<![\d.,]){re.escape(q.term)}(?![\w])")
        stating = {
            d for d, a in ARTICLES.items()
            if a.product == q.product and a.locale == q.locale and pattern.search(a.body_md)
        }
        assert q.relevant == stating, q.qid


def test_paraphrases_differ_from_the_plain_question_but_keep_the_ground_truth():
    simple = {(q.product, q.fact, q.locale): q for q in QUESTIONS if q.kind == "simple"}
    for q in (q for q in QUESTIONS if q.kind == "paraphrase"):
        plain = simple[(q.product, q.fact, q.locale)]
        assert q.text != plain.text
        assert q.relevant == plain.relevant


def test_ids_are_unique():
    assert len({q.qid for q in QUESTIONS}) == len(QUESTIONS)


# ---- generation evaluation set (M5): multi-hop and unanswerable questions, expected figures ----

from kbgen.questions import generate_eval_questions, stratified_sample  # noqa: E402
from ragcore.domain.grounding import figures  # noqa: E402

EVAL = generate_eval_questions(SHEET)


def of_kind(kind, locale=None):
    return [q for q in EVAL if q.kind == kind and (locale is None or q.locale == locale)]


def test_fact_questions_carry_the_figures_a_correct_answer_must_state():
    for q in of_kind("simple") + of_kind("paraphrase"):
        fact = SHEET.products[q.product].facts[q.fact]
        assert q.expected == frozenset(figures(figure(fact, q.locale))), q.qid
        assert q.abstain is False


def test_multi_hop_questions_need_two_facts_of_one_product():
    questions = of_kind("multi_hop", "es")
    assert len(questions) == 4 * len(SHEET.products)
    for q in questions:
        assert len(q.expected) >= 1 and q.fact is None
        facts = [f for f in SHEET.products[q.product].facts if f"-{f}-" in "".join(q.relevant)]
        assert len(facts) == 2, (q.qid, facts)
        for doc_id in q.relevant:
            assert doc_id in ARTICLES and ARTICLES[doc_id].locale == "es"


def test_multi_hop_expected_figures_are_those_of_both_facts():
    q = of_kind("multi_hop", "en")[0]
    states = [figure(SHEET.products[q.product].facts[f], "en") for f in SHEET.products[q.product].facts]
    stated = {n for s in states for n in figures(s)}
    assert q.expected <= stated and len(q.expected) >= 1


def test_unanswerable_questions_expect_an_abstention_and_have_no_ground_truth():
    for locale in ("es", "en"):
        questions = of_kind("no_answer", locale)
        assert len(questions) >= 10
        for q in questions:
            assert q.abstain is True and not q.relevant and not q.expected and q.locale == locale


def test_the_generation_set_has_every_answerable_kind_but_not_the_literal_exact_term_queries():
    assert {q.kind for q in EVAL} == {"simple", "paraphrase", "multi_hop", "no_answer"}
    assert len({q.qid for q in EVAL}) == len(EVAL)


def test_a_stratified_sample_is_deterministic_and_keeps_the_mix():
    first = stratified_sample(EVAL, 60, seed=7)

    assert stratified_sample(EVAL, 60, seed=7) == first
    assert stratified_sample(EVAL, 60, seed=8) != first
    assert len(first) == 60 and len({q.qid for q in first}) == 60
    counts = Counter(q.kind for q in first)
    assert set(counts) == {"simple", "paraphrase", "multi_hop", "no_answer"}
    assert counts["no_answer"] >= 6 and counts["multi_hop"] >= 6
