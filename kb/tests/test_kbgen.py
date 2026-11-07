"""Seam 5 (M1): product sheet (YAML) -> deterministic synthetic articles (PLAN.md §3.1, R2)."""
import re
from pathlib import Path

import pytest

from kbgen.generator import generate_articles, with_value
from kbgen.sheet import Sheet, SheetError, load_sheet, parse_sheet
from ragcore.domain.chunks import chunk_markdown

SHIPPED = Path(__file__).resolve().parents[1] / "product_sheet.yaml"

TINY = {
    "company": "NovaBank (fictional)",
    "seed": 1,
    "products": {
        "transfers": {
            "name": {"es": "Transferencias", "en": "Transfers"},
            "facts": {
                "intl_fee": {"label": {"es": "comisión internacional", "en": "international fee"},
                             "value": 2, "unit": "pct"},
                "daily_limit": {"label": {"es": "límite diario", "en": "daily limit"},
                                "value": 5000, "unit": "usd"},
                "settlement": {"label": {"es": "plazo de acreditación", "en": "settlement time"},
                               "value": "1-2", "unit": "bdays"},
            },
        }
    },
}


def tiny(**overrides) -> Sheet:
    return parse_sheet({**TINY, **overrides})


def by_id(articles):
    return {a.doc_id: a for a in articles}


def test_the_shipped_sheet_yields_a_few_hundred_articles_in_both_languages():
    articles = generate_articles(load_sheet(SHIPPED))

    assert 300 <= len(articles) <= 500
    assert {a.locale for a in articles} == {"es", "en"}
    assert len({a.doc_id for a in articles}) == len(articles)


def test_every_article_is_well_formed_and_chunkable():
    for a in generate_articles(load_sheet(SHIPPED)):
        assert re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", a.doc_id), a.doc_id
        assert a.title and a.body_md.startswith("# "), a.doc_id
        assert chunk_markdown(a.title, a.body_md), a.doc_id


def test_generation_is_deterministic_and_the_seed_changes_the_wording():
    sheet = load_sheet(SHIPPED)

    assert generate_articles(sheet) == generate_articles(sheet)
    reseeded = generate_articles(sheet.model_copy(update={"seed": sheet.seed + 1}))
    assert reseeded != generate_articles(sheet)


def test_figures_are_rendered_per_locale_exactly_as_the_sheet_says():
    articles = by_id(generate_articles(tiny()))

    assert "2%" in articles["transfers-intl_fee-faq-es"].body_md
    assert "2%" in articles["transfers-intl_fee-policy-en"].body_md
    assert "USD 5.000" in articles["transfers-daily_limit-faq-es"].body_md
    assert "USD 5,000" in articles["transfers-daily_limit-faq-en"].body_md
    assert "1-2 días hábiles" in articles["transfers-settlement-policy-es"].body_md
    assert "1-2 business days" in articles["transfers-settlement-policy-en"].body_md


def test_the_product_overview_overlaps_with_the_fact_articles():
    overview = by_id(generate_articles(tiny()))["transfers-overview-es"].body_md

    for figure in ("2%", "USD 5.000", "1-2 días hábiles"):
        assert figure in overview


def test_changing_one_fact_rewrites_only_the_articles_that_state_it():
    before = by_id(generate_articles(tiny()))
    after = by_id(generate_articles(with_value(tiny(), "transfers", "intl_fee", 3)))

    changed = {doc_id for doc_id in before if before[doc_id] != after[doc_id]}

    assert changed == {
        "transfers-intl_fee-faq-es", "transfers-intl_fee-faq-en",
        "transfers-intl_fee-policy-es", "transfers-intl_fee-policy-en",
        "transfers-overview-es", "transfers-overview-en",
    }
    assert "3%" in after["transfers-intl_fee-faq-es"].body_md
    assert "2%" not in after["transfers-intl_fee-faq-es"].body_md


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d["products"]["transfers"]["facts"]["intl_fee"].update(unit="furlongs"),
        lambda d: d["products"]["transfers"]["facts"]["intl_fee"]["label"].pop("en"),
        lambda d: d["products"]["transfers"].pop("name"),
        lambda d: d["products"].update({"bad id": {"name": {"es": "x", "en": "x"}, "facts": {}}}),
    ],
)
def test_an_invalid_sheet_is_rejected_with_a_clear_error(mutation):
    import copy

    data = copy.deepcopy(TINY)
    mutation(data)

    with pytest.raises(SheetError):
        parse_sheet(data)
