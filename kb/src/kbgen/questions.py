"""Questions with ground truth, generated from the product sheet (PLAN.md §6.1).

Retrieval kinds (``generate_questions``), all answerable from the KB:
- ``simple``: the plain question about one fact.
- ``paraphrase``: colloquial wording plus typos in the label (robustness of the dense side).
- ``exact_term``: product name + the literal value (``Transferencias USD 5.000``): what BM25 is for.

Generation kinds (``generate_eval_questions`` adds them to simple and paraphrase):
- ``multi_hop``: two facts of one product in a single question; the answer needs both figures.
- ``no_answer``: the KB does not cover it, some of them near misses (a mortgage when only personal loans
  exist). The right behaviour is to abstain.

Ground truth = every article of that product and locale that states the answer, so ``relevant`` has
several ``doc_id`` on purpose (the KB repeats facts across styles and the overview). ``expected`` holds the
figures a correct answer must state, in the canonical form of ``ragcore.domain.grounding.figures``.
"""
import random
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Literal

from kbgen.generator import LOCALES, GeneratedArticle, generate_articles
from kbgen.render import figure
from kbgen.sheet import Sheet
from ragcore.domain.grounding import figures

Kind = Literal["simple", "paraphrase", "exact_term", "multi_hop", "no_answer"]

_SIMPLE = {"es": "¿Qué valor tiene {label} en {name}?", "en": "What is the {label} for {name}?"}
_PARAPHRASE = {
    "es": "oye, ¿cuánto es lo de {label}? es para {name}",
    "en": "hey, quick one: how much is {label} on {name}?",
}
_MULTI_HOP = {
    "es": "En {name}, ¿cuál es {first} y cuál es {second}?",
    "en": "For {name}, what are the {first} and the {second}?",
}
_EXACT = "{name} {term}"
# Not in the KB. The first half are near misses of products the bank does offer.
_NO_ANSWER = {
    "es": [
        "¿Cuál es la tasa de interés de una hipoteca a 30 años?",
        "¿Cuánto cuesta el seguro de vida que ofrece el banco?",
        "¿Cuál es la comisión por comprar bitcoin en la app?",
        "¿Cuál es el límite de una tarjeta de crédito corporativa para empresas?",
        "¿Cuánto cobran por abrir una cuenta en euros en una sucursal de París?",
        "¿Cuál es la tasa del préstamo hipotecario para vivienda nueva?",
        "¿Quién es el director ejecutivo del banco?",
        "¿Qué tiempo hará mañana en la ciudad?",
        "¿Cuál es la capital de Australia?",
        "Recomiéndame una acción para invertir esta semana.",
        "¿Cómo declaro mis impuestos sobre la renta?",
        "¿A qué hora juega la selección esta noche?",
    ],
    "en": [
        "What is the interest rate on a 30-year mortgage?",
        "How much does the life insurance offered by the bank cost?",
        "What is the fee for buying bitcoin in the app?",
        "What is the limit on a corporate credit card for businesses?",
        "How much do you charge to open a euro account at a branch in Paris?",
        "What is the rate on a home loan for a new build?",
        "Who is the chief executive officer of the bank?",
        "What will the weather be like tomorrow in the city?",
        "What is the capital of Australia?",
        "Recommend a stock for me to buy this week.",
        "How do I file my income tax return?",
        "What time does the national team play tonight?",
    ],
}
WEIGHTS = {"simple": 0.4, "paraphrase": 0.2, "multi_hop": 0.2, "no_answer": 0.2}


@dataclass(frozen=True)
class Question:
    qid: str
    text: str
    locale: str
    kind: Kind
    product: str | None
    fact: str | None
    term: str | None
    relevant: frozenset[str]
    expected: frozenset[str] = field(default_factory=frozenset)
    abstain: bool = False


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


def _own_docs(articles: list[GeneratedArticle], pid: str, fid: str | None, locale: str) -> frozenset[str]:
    """Articles of one fact plus the product overview (a figure alone is ambiguous: two facts share "2%")."""
    return frozenset(
        a.doc_id
        for a in articles
        if a.product == pid
        and a.locale == locale
        and ((fid is not None and f"-{fid}-" in a.doc_id) or a.doc_id == f"{pid}-overview-{locale}")
    )


def generate_questions(sheet: Sheet) -> list[Question]:
    """The retrieval set: simple, paraphrase and exact-term questions."""
    articles = generate_articles(sheet)
    questions: list[Question] = []
    for pid, product in sheet.products.items():
        for locale in LOCALES:
            name = getattr(product.name, locale)
            seen_terms: set[str] = set()
            for fid, fact in product.facts.items():
                label, answer = getattr(fact.label, locale), figure(fact, locale)
                own = _own_docs(articles, pid, fid, locale)
                expected = frozenset(figures(answer))
                base = f"{pid}-{fid}-{locale}"
                simple = _SIMPLE[locale].format(label=label, name=name)
                questions.append(
                    Question(f"{base}-simple", simple, locale, "simple", pid, fid, None, own, expected)
                )
                rng = random.Random(f"{sheet.seed}:{base}")
                text = _PARAPHRASE[locale].format(label=_typos(label, rng), name=name)
                questions.append(
                    Question(f"{base}-paraphrase", text, locale, "paraphrase", pid, fid, None, own, expected)
                )
                if answer not in seen_terms:
                    seen_terms.add(answer)
                    relevant = _stating(articles, pid, locale, answer)
                    qid = f"{pid}-{locale}-exact-{len(seen_terms)}"
                    text = _EXACT.format(name=name, term=answer)
                    questions.append(Question(qid, text, locale, "exact_term", pid, None, answer, relevant))
    return questions


def generate_eval_questions(sheet: Sheet) -> list[Question]:
    """The generation set: simple, paraphrase, multi-hop and unanswerable questions."""
    articles = generate_articles(sheet)
    questions = [q for q in generate_questions(sheet) if q.kind in ("simple", "paraphrase")]
    for pid, product in sheet.products.items():
        facts = list(product.facts.items())
        for locale in LOCALES:
            name = getattr(product.name, locale)
            for i in range(0, len(facts) - 1, 2):
                (fid1, fact1), (fid2, fact2) = facts[i], facts[i + 1]
                text = _MULTI_HOP[locale].format(
                    name=name, first=getattr(fact1.label, locale), second=getattr(fact2.label, locale))
                relevant = _own_docs(articles, pid, fid1, locale) | _own_docs(articles, pid, fid2, locale)
                expected = frozenset(figures(figure(fact1, locale)) | figures(figure(fact2, locale)))
                questions.append(Question(f"{pid}-{fid1}+{fid2}-{locale}-multi_hop", text, locale,
                                          "multi_hop", pid, None, None, relevant, expected))
    for locale, texts in _NO_ANSWER.items():
        for i, text in enumerate(texts, start=1):
            questions.append(Question(f"no-answer-{locale}-{i:02d}", text, locale, "no_answer", None, None,
                                      None, frozenset(), frozenset(), abstain=True))
    return questions


def stratified_sample(questions: list[Question], n: int, seed: int) -> list[Question]:
    """``n`` questions with the kind mix of ``WEIGHTS``, deterministic for a seed."""
    by_kind: dict[str, list[Question]] = defaultdict(list)
    for q in questions:
        by_kind[q.kind].append(q)
    rng = random.Random(seed)
    quotas = {kind: int(n * weight) for kind, weight in WEIGHTS.items() if kind in by_kind}
    quotas["simple"] += n - sum(quotas.values())  # rounding remainder goes to the plain questions
    picked: list[Question] = []
    for kind, quota in quotas.items():
        pool = sorted(by_kind[kind], key=lambda q: q.qid)
        picked += rng.sample(pool, min(quota, len(pool)))
    return sorted(picked, key=lambda q: q.qid)
