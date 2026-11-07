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
