"""Seam 1b (M2): turning raw topic values into events; invalid ones go to the DLQ (PLAN.md §4.2)."""
import json

from ragcore.application.indexing import parse_events

VALID = {
    "event_id": "a#v1", "op": "upsert", "doc_id": "a", "doc_version": 1, "title": "T", "body_md": "B",
    "locale": "es", "product": "p", "updated_at": "2026-11-07T12:00:00Z", "ts_commit_ns": 5,
}


def test_valid_json_values_become_events_in_order():
    other = {**VALID, "event_id": "b#v1", "doc_id": "b"}

    parsed = parse_events([json.dumps(VALID), json.dumps(other).encode()])

    assert [e.doc_id for e in parsed.events] == ["a", "b"] and parsed.invalid == []


def test_malformed_and_schema_invalid_values_are_reported_not_raised():
    bad_version = {**VALID, "doc_version": 0}
    values = ["not json at all", json.dumps(bad_version), json.dumps(VALID), b"\xff\xfe"]

    parsed = parse_events(values)

    assert [e.event_id for e in parsed.events] == ["a#v1"]
    assert len(parsed.invalid) == 3
    assert all(reason for _, reason in parsed.invalid)


def test_a_raw_batch_indexes_the_valid_events_and_sends_the_rest_to_the_dlq():
    from ragcore.application.indexing import handle_raw_batch

    class Embedder:
        dim = 2

        def embed_passages(self, texts):
            return [[1.0, 0.0] for _ in texts]

    class Index:
        def __init__(self):
            self.upserted = []

        def upsert(self, chunks):
            self.upserted.extend(chunks)

        def delete_doc(self, doc_id, from_chunk_index=0):
            pass

    class Versions:
        def __init__(self):
            self.data = {}

        def get_many(self, ids):
            return {i: self.data[i] for i in ids if i in self.data}

        def set_many(self, versions):
            self.data.update(versions)

    index, versions, dlq = Index(), Versions(), []

    result = handle_raw_batch(
        [json.dumps({**VALID, "body_md": "## S\ntext"}), "garbage"],
        embedder=Embedder(), indexes=[index], versions=versions, on_invalid=dlq.extend,
    )

    assert result.indexed_docs == 1 and len(index.upserted) == 1
    assert [raw for raw, _ in dlq] == ["garbage"] and versions.data == {"a": 1}
