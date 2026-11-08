"""Seam 1 (M2): the micro-batch indexing use case, the four cases of PLAN.md §4.1, with fake adapters."""
from datetime import UTC, datetime

import pytest

from ragcore.application.indexing import process_batch
from ragcore.domain.chunks import EmbeddedChunk
from ragcore.domain.contracts import KBChange

NOW = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)
THREE_SECTIONS = "## Fees\nfee text\n\n## Limits\nlimit text\n\n## Deadlines\ndeadline text\n"
ONE_SECTION = "## Fees\nfee text only\n"


def upsert(doc_id="a", version=1, body=THREE_SECTIONS, title="Title"):
    return KBChange(event_id=f"{doc_id}#v{version}", op="upsert", doc_id=doc_id, doc_version=version,
                    title=title, body_md=body, locale="es", product="p", updated_at=NOW, ts_commit_ns=1)


def delete(doc_id="a", version=2):
    return KBChange(event_id=f"{doc_id}#v{version}", op="delete", doc_id=doc_id, doc_version=version,
                    locale="es", updated_at=NOW, ts_commit_ns=1)


class FakeEmbedder:
    dim = 3

    def __init__(self):
        self.batches: list[list[str]] = []

    def embed_passages(self, texts):
        self.batches.append(list(texts))
        return [[float(len(t)), float(sum(map(ord, t)) % 97), 1.0] for t in texts]

    def embed_query(self, text):
        return self.embed_passages([text])[0]


class FakeIndex:
    def __init__(self):
        self.points: dict[str, EmbeddedChunk] = {}
        self.fail_next_upsert = False

    def upsert(self, chunks):
        if self.fail_next_upsert:
            self.fail_next_upsert = False
            raise ConnectionError("index down")
        for c in chunks:
            self.points[c.chunk.point_id] = c

    def delete_doc(self, doc_id, from_chunk_index=0):
        self.points = {
            pid: c for pid, c in self.points.items()
            if not (c.chunk.doc_id == doc_id and c.chunk.chunk_index >= from_chunk_index)
        }

    def search(self, query):
        raise NotImplementedError

    def chunks_of(self, doc_id):
        return sorted(c.chunk.chunk_index for c in self.points.values() if c.chunk.doc_id == doc_id)


class DictVersions:
    def __init__(self, initial=None):
        self.data = dict(initial or {})

    def get_many(self, doc_ids):
        return {d: self.data[d] for d in doc_ids if d in self.data}

    def set_many(self, versions):
        self.data.update(versions)


@pytest.fixture
def env():
    return FakeEmbedder(), FakeIndex(), FakeIndex(), DictVersions()


def run(events, env, **kw):
    embedder, qdrant, pgvector, versions = env
    return process_batch(events, embedder=embedder, indexes=[qdrant, pgvector], versions=versions, **kw)


def test_case_new_article_inserts_its_chunks_in_both_indexes_with_identical_vectors(env):
    embedder, qdrant, pgvector, versions = env

    run([upsert()], env)

    assert qdrant.chunks_of("a") == pgvector.chunks_of("a") == [0, 1, 2]
    assert {p: c.vector for p, c in qdrant.points.items()} == {
        p: c.vector for p, c in pgvector.points.items()
    }
    assert versions.data == {"a": 1}


def test_case_edited_article_updates_chunks_and_removes_the_leftovers(env):
    _, qdrant, pgvector, _ = env
    run([upsert(version=1)], env)

    run([upsert(version=2, body=ONE_SECTION)], env)

    assert qdrant.chunks_of("a") == pgvector.chunks_of("a") == [0]
    assert "fee text only" in qdrant.points[next(iter(qdrant.points))].chunk.text


def test_case_deleted_article_removes_every_chunk_everywhere(env):
    _, qdrant, pgvector, versions = env
    run([upsert()], env)

    run([delete()], env)

    assert qdrant.points == {} and pgvector.points == {}
    assert versions.data == {"a": 2}


def test_case_late_old_event_is_ignored_without_embedding_anything(env):
    embedder, qdrant, _, versions = env
    versions.data["a"] = 3

    result = run([upsert(version=2)], env)

    assert qdrant.points == {} and embedder.batches == []
    assert (result.stale, versions.data) == (1, {"a": 3})


def test_replaying_the_same_version_does_not_embed_again(env):
    embedder, *_ = env
    run([upsert()], env)
    calls = len(embedder.batches)

    result = run([upsert()], env)

    assert len(embedder.batches) == calls and result.stale == 1


def test_five_quick_edits_in_one_batch_are_embedded_once(env):
    embedder, qdrant, _, versions = env

    result = run([upsert(version=v, body=f"## S\nbody {v}\n") for v in (1, 2, 3, 4, 5)], env)

    assert sum(len(b) for b in embedder.batches) == 1
    assert "body 5" in next(iter(qdrant.points.values())).chunk.text
    assert versions.data == {"a": 5} and result.indexed_docs == 1


def test_delete_after_upsert_in_the_same_batch_only_deletes(env):
    embedder, qdrant, _, versions = env

    run([upsert(version=1), delete(version=2)], env)

    assert embedder.batches == [] and qdrant.points == {} and versions.data == {"a": 2}


def test_restore_after_delete_in_the_same_batch_only_indexes_the_last_version(env):
    _, qdrant, _, versions = env
    run([upsert(version=1)], env)

    run([delete(version=2), upsert(version=3, body=ONE_SECTION)], env)

    assert qdrant.chunks_of("a") == [0] and versions.data == {"a": 3}


def test_a_failure_in_the_second_index_records_no_version_and_the_replay_converges(env):
    _, qdrant, pgvector, versions = env
    pgvector.fail_next_upsert = True

    with pytest.raises(ConnectionError):
        run([upsert()], env)
    assert versions.data == {}

    run([upsert()], env)
    assert qdrant.points.keys() == pgvector.points.keys() and versions.data == {"a": 1}


def test_embeddings_are_requested_in_batches_of_at_most_the_configured_size(env):
    embedder, *_ = env
    body = "".join(f"## S{i}\ntext {i}\n\n" for i in range(10))

    run([upsert(body=body)], env, embed_batch=4)

    assert [len(b) for b in embedder.batches] == [4, 4, 2]


class RecordingInvalidator:
    """Remembers what it was asked and what the indexes held at that moment (ADR-0003: index first)."""

    def __init__(self, qdrant, fail=False):
        self.calls, self.fail, self.qdrant = [], fail, qdrant

    def invalidate(self, doc_ids):
        if self.fail:
            raise ConnectionError("gateway down")
        self.calls.append((sorted(doc_ids), self.qdrant.chunks_of("a")))


def test_the_cache_is_invalidated_only_after_the_indexes_hold_the_new_version(env):
    _, qdrant, _, _ = env
    cache = RecordingInvalidator(qdrant)

    run([upsert(), upsert(doc_id="b")], env, invalidator=cache)

    assert cache.calls == [(["a", "b"], [0, 1, 2])]


def test_deleted_articles_are_invalidated_too(env):
    _, qdrant, _, _ = env
    run([upsert()], env)
    cache = RecordingInvalidator(qdrant)

    run([delete()], env, invalidator=cache)

    assert cache.calls == [(["a"], [])]


def test_stale_and_replayed_events_do_not_touch_the_cache(env):
    _, qdrant, _, _ = env
    run([upsert()], env)
    cache = RecordingInvalidator(qdrant)

    run([upsert()], env, invalidator=cache)

    assert cache.calls == []


def test_a_failed_invalidation_records_no_version_so_the_replay_invalidates_again(env):
    _, qdrant, _, versions = env
    with pytest.raises(ConnectionError):
        run([upsert()], env, invalidator=RecordingInvalidator(qdrant, fail=True))
    assert versions.data == {}

    cache = RecordingInvalidator(qdrant)
    run([upsert()], env, invalidator=cache)

    assert cache.calls == [(["a"], [0, 1, 2])] and versions.data == {"a": 1}


def test_the_result_reports_the_oldest_commit_so_the_caller_can_measure_lag(env):
    first = upsert(doc_id="a").model_copy(update={"ts_commit_ns": 500})
    second = upsert(doc_id="b").model_copy(update={"ts_commit_ns": 900})

    result = run([second, first], env)

    assert result.oldest_commit_ns == 500
    assert run([], env).oldest_commit_ns is None
