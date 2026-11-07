"""Sparse (BM25-style) side of hybrid retrieval: term frequencies hashed to stable ids (PLAN.md §5.1)."""
from ragcore.domain.sparse import sparse_vector, tokenize


def test_tokenize_folds_accents_and_case_and_splits_on_punctuation():
    assert tokenize("Comisión INTERNACIONAL: 2%") == ["comision", "internacional", "2"]


def test_a_freshness_marker_is_findable_by_its_own_pieces():
    marker = "FRESHNESS-3f2a9c1e-77ab"

    assert set(tokenize(marker)) <= set(tokenize(f"intro text {marker} more"))


def test_sparse_vector_counts_term_frequency_and_is_stable_across_calls():
    indices, values = sparse_vector("tarjeta tarjeta cuota")

    assert sorted(values) == [1.0, 2.0]
    assert (indices, values) == sparse_vector("tarjeta tarjeta cuota")
    assert indices == sorted(indices) and len(set(indices)) == len(indices)


def test_same_word_with_and_without_accent_maps_to_the_same_index():
    assert sparse_vector("comisión")[0] == sparse_vector("comision")[0]


def test_empty_text_gives_an_empty_vector():
    assert sparse_vector("  ...  ") == ([], [])
