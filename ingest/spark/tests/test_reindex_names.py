"""Seam 6 (M2): naming of the next blue/green collection."""
from rag_ingest.reindex import next_collection_name


def test_first_reindex_after_the_initial_collection_is_v2():
    assert next_collection_name(["kb_v1"]) == "kb_v2"


def test_the_highest_version_wins_and_unrelated_names_are_ignored():
    assert next_collection_name(["kb_v2", "kb_v10", "kb_v3", "other", "kb_vx"]) == "kb_v11"


def test_with_no_collections_it_starts_at_v1():
    assert next_collection_name([]) == "kb_v1"
