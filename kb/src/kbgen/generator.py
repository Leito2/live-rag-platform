"""Deterministic article generator (PLAN.md §3.1, R2): same sheet + seed => same articles.

Styles vary the wording, ``overview`` repeats every fact of a product (deliberate overlap), and
``with_value`` lets the freshness demo change one fact and regenerate only the articles that state it.
"""
import random
from dataclasses import dataclass

from kbgen.render import figure
from kbgen.sheet import Fact, Product, Sheet

LOCALES = ("es", "en")

_FAQ = {
    "es": [
        "## Pregunta\nQuiero saber el dato de **{label}** en {name}.\n\n## Respuesta\n{label}: **{fig}**.",
        "## Pregunta\n¿Qué valor tiene hoy **{label}** ({name})?\n\n"
        "## Respuesta\nEl valor vigente de {label} es **{fig}**. Aplica a todos los clientes de {company}.",
        "## Pregunta\nDatos de {name}: **{label}**.\n\n"
        "## Respuesta\nSegún la tarifa actual, {label} equivale a **{fig}**.",
    ],
    "en": [
        "## Question\nI need the figure for **{label}** in {name}.\n\n## Answer\n{label}: **{fig}**.",
        "## Question\nWhat is **{label}** today ({name})?\n\n"
        "## Answer\nThe current {label} is **{fig}**. It applies to every {company} customer.",
        "## Question\n{name} details: **{label}**.\n\n"
        "## Answer\nUnder the current rate card, {label} is **{fig}**.",
    ],
}
_POLICY = {
    "es": [
        "## Política\nEn {name}, **{label}** se fija en **{fig}**.\n\n"
        "## Vigencia\nEsta política rige para los clientes de {company} hasta nuevo aviso.",
        "## Condiciones\n{name}: {label} = **{fig}**.\n\n"
        "## Notas\nLas condiciones pueden cambiar; consulta siempre la versión más reciente.",
        "## Resumen de la política\nLa política de {name} establece para {label}: **{fig}**.\n\n"
        "## Alcance\nAplica a cuentas personales.",
    ],
    "en": [
        "## Policy\nIn {name}, **{label}** is set at **{fig}**.\n\n"
        "## Validity\nThis policy applies to {company} customers until further notice.",
        "## Terms\n{name}: {label} = **{fig}**.\n\n"
        "## Notes\nTerms may change; always check the latest version.",
        "## Policy summary\nThe {name} policy sets {label} at: **{fig}**.\n\n"
        "## Scope\nApplies to personal accounts.",
    ],
}
_SUFFIX = {
    "faq": {"es": "preguntas frecuentes", "en": "FAQ"},
    "policy": {"es": "política", "en": "policy"},
}
_OVERVIEW = {"es": ("resumen", "Condiciones principales"), "en": ("overview", "Key terms")}
_STYLES = {"faq": _FAQ, "policy": _POLICY}


@dataclass(frozen=True)
class GeneratedArticle:
    doc_id: str
    title: str
    body_md: str
    locale: str
    product: str


def _fact_article(sheet: Sheet, pid: str, product: Product, fid: str, fact: Fact, style: str, locale: str):
    doc_id = f"{pid}-{fid}-{style}-{locale}"
    variants = _STYLES[style][locale]
    template = random.Random(f"{sheet.seed}:{doc_id}").choice(variants)
    name, label = getattr(product.name, locale), getattr(fact.label, locale)
    title = f"{name}: {label} ({_SUFFIX[style][locale]})"
    body = template.format(name=name, label=label, fig=figure(fact, locale), company=sheet.company)
    return GeneratedArticle(doc_id, title, f"# {title}\n\n{body}\n", locale, pid)


def _overview(pid: str, product: Product, locale: str) -> GeneratedArticle:
    word, heading = _OVERVIEW[locale]
    name = getattr(product.name, locale)
    title = f"{name}: {word}"
    lines = "\n".join(
        f"- {getattr(f.label, locale)}: **{figure(f, locale)}**" for f in product.facts.values()
    )
    body = f"# {title}\n\n## {heading}\n{lines}\n"
    return GeneratedArticle(f"{pid}-overview-{locale}", title, body, locale, pid)


def generate_articles(sheet: Sheet) -> list[GeneratedArticle]:
    articles: list[GeneratedArticle] = []
    for pid, product in sheet.products.items():
        for locale in LOCALES:
            articles.append(_overview(pid, product, locale))
            for fid, fact in product.facts.items():
                for style in _STYLES:
                    articles.append(_fact_article(sheet, pid, product, fid, fact, style, locale))
    return articles


def with_value(sheet: Sheet, product: str, fact: str, value: int | float | str) -> Sheet:
    """Copy of the sheet with one fact changed (what an editor does in the CMS)."""
    copy = sheet.model_copy(deep=True)
    copy.products[product].facts[fact].value = value
    return copy
