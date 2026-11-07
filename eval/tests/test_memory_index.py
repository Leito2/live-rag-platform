"""The in-memory BM25 index: the lexical baseline that lets CI run a retrieval gate without any service."""
from datetime import UTC, datetime

from rag_eval.memory_index import LexicalMemoryIndex
from ragcore.domain.chunks import Chunk, EmbeddedChunk
from ragcore.domain.search import SearchQuery

NOW = datetime(2026, 11, 7, tzinfo=UTC)


def chunk(doc_id, text, index=0, locale="es"):
    return EmbeddedChunk(Chunk(doc_id, index, 1, "T", text, locale, "p", NOW), [0.0])


def search(index, text, k=3, locale=None):
    return [h.chunk.doc_id for h in index.search(SearchQuery(text=text, vector=[0.0], k=k, locale=locale))]


def test_the_rarer_the_shared_term_the_higher_the_chunk_ranks():
    index = LexicalMemoryIndex()
    index.upsert([chunk("a", "tarjeta tarjeta límite"), chunk("b", "tarjeta comisión"),
                  chunk("c", "cuenta comisión comisión")])

    assert search(index, "límite tarjeta")[0] == "a"
    assert search(index, "comisión cuenta")[0] == "c"


def test_accents_and_case_do_not_matter():
    index = LexicalMemoryIndex()
    index.upsert([chunk("a", "Comisión Mensual")])

    assert search(index, "comision mensual") == ["a"]


def test_chunks_sharing_no_term_are_not_returned():
    index = LexicalMemoryIndex()
    index.upsert([chunk("a", "alpha"), chunk("b", "beta")])

    assert search(index, "gamma") == []


def test_locale_filter_and_delete_doc():
    index = LexicalMemoryIndex()
    index.upsert([chunk("es1", "tarjeta", locale="es"), chunk("en1", "tarjeta", locale="en"),
                  chunk("es1", "tarjeta dos", index=1)])

    assert search(index, "tarjeta", locale="en") == ["en1"]

    index.delete_doc("es1", from_chunk_index=1)
    assert index.count() == 2
    index.delete_doc("es1")
    assert index.count() == 1


def test_upserting_the_same_chunk_replaces_it():
    index = LexicalMemoryIndex()
    index.upsert([chunk("a", "old words")])
    index.upsert([chunk("a", "new words")])

    assert index.count() == 1
    assert search(index, "old") == []
    assert search(index, "new") == ["a"]
