import math

import pytest

from rag_eval.metrics import hit_at_k, ndcg_at_k, recall_at_k, reciprocal_rank

RELEVANT = {"a", "b"}


def test_recall_is_the_share_of_relevant_docs_found_in_the_top_k():
    assert recall_at_k(["a", "x", "b", "y"], RELEVANT, 2) == 0.5
    assert recall_at_k(["a", "x", "b", "y"], RELEVANT, 3) == 1.0


def test_repeated_chunks_of_one_doc_count_once():
    assert recall_at_k(["a", "a", "a", "b"], RELEVANT, 4) == 1.0
    assert recall_at_k(["a", "a", "a", "b"], RELEVANT, 3) == 0.5


def test_hit_is_whether_any_relevant_doc_is_in_the_top_k():
    assert hit_at_k(["x", "b"], RELEVANT, 2) == 1.0
    assert hit_at_k(["x", "y", "b"], RELEVANT, 2) == 0.0


def test_reciprocal_rank_uses_the_first_relevant_position():
    assert reciprocal_rank(["x", "y", "b"], RELEVANT) == pytest.approx(1 / 3)
    assert reciprocal_rank(["x", "y"], RELEVANT) == 0.0


def test_ndcg_is_one_for_a_perfect_ranking_and_lower_when_relevant_docs_sink():
    assert ndcg_at_k(["a", "b", "x"], RELEVANT, 3) == pytest.approx(1.0)
    worse = ndcg_at_k(["x", "a", "b"], RELEVANT, 3)
    assert worse == pytest.approx((1 / math.log2(3) + 1 / math.log2(4)) / (1 + 1 / math.log2(3)))
    assert worse < 1.0


def test_a_question_without_relevant_docs_is_not_scoreable():
    with pytest.raises(ValueError):
        recall_at_k(["a"], set(), 5)
