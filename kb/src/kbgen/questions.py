"""Retrieval questions with ground truth, generated from the product sheet (PLAN.md §6.1).

Three kinds, all answerable from the KB:
- ``simple``: the plain question about one fact.
- ``paraphrase``: colloquial wording plus typos in the label (robustness of the dense side).
- ``exact_term``: product name + the literal value (``Transferencias USD 5.000``): what BM25 is for.

Ground truth = every article of that product and locale that states the answer, so ``relevant`` has
several ``doc_id`` on purpose (the KB repeats facts across styles and the overview).
"""
import random
import re
from dataclasses import dataclass
from typing import Literal

from kbgen.generator import LOCALES, GeneratedArticle, generate_articles
from kbgen.render import figure
from kbgen.sheet import Sheet

Kind = Literal["simple", "paraphrase", "exact_term"]

_SIMPLE = {"es": "¿Qué valor tiene {label} en {name}?", "en": "What is the {label} for {name}?"}
_PARAPHRASE = {
    "es": "oye, ¿cuánto es lo de {label}? es para {name}",
    "en": "hey, quick one: how much is {label} on {name}?",
}
_EXACT = "{name} {term}"


@dataclass(frozen=True)
class Question:
    qid: str
    text: str
    locale: str
    kind: Kind
    product: str
    fact: str | None
    term: str | None
    relevant: frozenset[str]


def _typos(text: str, rng: random.Random, words: int = 2) -> str:
    """Swap two adjacent letters inside the longest words (deterministic given ``rng``)."""
    tokens = text.split(" ")
    longest = sorted((i for i, t in enumerate(tokens) if len(t) >= 6), key=lambda i: -len(tokens[i]))
    for i in longest[:words]:
        word = tokens[i]
        j = rng.randrange(1, len(word) - 2)
        tokens[i] = word[:j] + word[j + 1] + word[j] + word[j + 2:]
    return " ".join(tokens)


def _stating(articles: list[GeneratedArticle], product: str, locale: str, answer: str) -> frozenset[str]:
    pattern = re.compile(rf"(?<![\d.,]){re.escape(answer)}(?![\w])")
    return frozenset(
        a.doc_id
        for a in articles
        if a.product == product and a.locale == locale and pattern.search(a.body_md)
    )


def generate_questions(sheet: Sheet) -> list[Question]:
    articles = generate_articles(sheet)
    questions: list[Question] = []
    for pid, product in sheet.products.items():
        for locale in LOCALES:
            name = getattr(product.name, locale)
            seen_terms: set[str] = set()
            for fid, fact in product.facts.items():
                label, answer = getattr(fact.label, locale), figure(fact, locale)
                # Articles of this fact: the figure alone is ambiguous (two facts can share "2%"),
                # so the fact's own articles are those whose doc_id names the fact, plus the overview.
                own = frozenset(
                    a.doc_id
                    for a in articles
                    if a.product == pid
                    and a.locale == locale
                    and (f"-{fid}-" in a.doc_id or a.doc_id == f"{pid}-overview-{locale}")
                )
                base = f"{pid}-{fid}-{locale}"
                simple = _SIMPLE[locale].format(label=label, name=name)
                questions.append(Question(f"{base}-simple", simple, locale, "simple", pid, fid, None, own))
                rng = random.Random(f"{sheet.seed}:{base}")
                text = _PARAPHRASE[locale].format(label=_typos(label, rng), name=name)
                questions.append(
                    Question(f"{base}-paraphrase", text, locale, "paraphrase", pid, fid, None, own)
                )
                if answer not in seen_terms:
                    seen_terms.add(answer)
                    relevant = _stating(articles, pid, locale, answer)
                    qid = f"{pid}-{locale}-exact-{len(seen_terms)}"
                    text = _EXACT.format(name=name, term=answer)
                    questions.append(Question(qid, text, locale, "exact_term", pid, None, answer, relevant))
    return questions
