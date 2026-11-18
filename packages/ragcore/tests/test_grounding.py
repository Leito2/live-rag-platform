"""Seam 1 (M5): figure-consistency check. The default $0 groundedness verifier (PLAN.md §5.3, §16)."""
from ragcore.domain.grounding import citation_numbers, figures, split_claims, unsupported_claims

SOURCES = [
    "Transferencias: límite diario USD 5.000. La comisión internacional es 2%.",
    "Tarjetas: el costo de reposición es USD 10 y el plazo de entrega 5 días hábiles. "
    "Compras en el exterior 1,5%.",
]


def test_figures_ignore_how_a_locale_writes_separators():
    assert figures("USD 5.000") == figures("USD 5,000") == {"5000"}
    assert figures("comisión 1,5% y 1.5%") == {"15"}
    assert figures("entre 3-5 días") == {"3", "5"}
    assert figures("sin cifras") == set()


def test_a_space_as_thousands_separator_is_part_of_the_number():
    assert figures("USD 5 000") == figures("USD 5 000") == figures("USD 5 000") == {"5000"}
    assert figures("USD 5 000", join_spaces=False) == {"5", "000"}
    assert figures("hasta 10 000,50 y 3 días") == {"1000050", "3"}


def test_claims_are_sentences_and_a_decimal_point_does_not_split_them():
    text = "El límite es USD 5.000 [1]. La comisión es 1.5% [2]. ¿Algo más?"

    assert split_claims(text) == ["El límite es USD 5.000 [1].", "La comisión es 1.5% [2].", "¿Algo más?"]


def test_an_answer_whose_figures_all_appear_in_the_sources_is_grounded():
    answer = "El límite diario es USD 5,000 [1]. Reponer la tarjeta cuesta USD 10 [2]."

    assert unsupported_claims(answer, SOURCES) == []


def test_a_figure_that_no_source_states_is_an_unsupported_claim():
    answer = "El límite diario es USD 8.000 [1]. La comisión internacional es 2% [1]."

    assert unsupported_claims(answer, SOURCES) == ["El límite diario es USD 8.000 [1]."]


def test_sentences_without_figures_cannot_be_judged_by_this_check_and_pass():
    assert unsupported_claims("Las condiciones pueden cambiar [1].", SOURCES) == []


def test_a_figure_from_the_question_is_not_evidence():
    # The sources are the only evidence: echoing the user's number back is not support.
    assert unsupported_claims("Sí, el límite es USD 9.999.", SOURCES) == ["Sí, el límite es USD 9.999."]


def test_citation_numbers_read_both_the_ascii_and_the_full_width_marker_forms():
    text = "Fee is 2% [1]. Limit is 5 000 【3】 and 【2†L1-L4】."

    assert citation_numbers(text) == {1, 2, 3}
    assert citation_numbers("No markers, 2% and [x] only.") == set()


def test_a_full_width_citation_number_is_not_read_as_a_figure_of_the_claim():
    # "2" is the citation, not a stated figure: the answer says 5 and the source says 5
    assert unsupported_claims("The limit is 5 【2】.", ["Limit: 5."]) == []
    assert unsupported_claims("The limit is 5 [2].", ["Limit: 5."]) == []


def test_a_group_of_citations_counts_every_source_in_it():
    text = "Fee 2% [1, 3]. Limit 5 [2,4] and 【5, 6】 or [7; 8]."
    assert citation_numbers(text) == {1, 2, 3, 4, 5, 6, 7, 8}
    assert unsupported_claims("The limit is 5 [2, 3].", ["Limit: 5."]) == []


def test_the_same_figure_written_with_a_space_is_supported_by_a_source_that_uses_a_dot():
    assert unsupported_claims("El límite es USD 5 000 [1].", SOURCES) == []
    assert unsupported_claims("El límite es USD 6 000 [1].", SOURCES) != []
    # a source that itself writes "2 100" as two numbers still supports an answer that splits them
    assert unsupported_claims("Son 2 y 100.", ["Plan 2 100 días"]) == []
