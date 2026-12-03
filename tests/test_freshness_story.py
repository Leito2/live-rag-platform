"""Step 6: the freshness story keeps its promises without a stack: the order of the steps, the numbers it
reports, and that the knowledge base is put back even when the story fails."""
import importlib.util
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]


def load():
    spec = importlib.util.spec_from_file_location("freshness_story", ROOT / "scripts" / "freshness_story.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


story = load()
ORIGINALS = {"a-faq": "limit is **USD 5,000**.", "b-policy": "policy: **USD 5,000**. Scope: personal."}


class World:
    """A fake CMS + index: an edit becomes searchable after `lag` polls."""

    def __init__(self, lag=3):
        self.bodies, self.lag, self.polls, self.log, self.ticks = {}, lag, {}, [], 0

    def put(self, doc, body):
        self.bodies[doc] = body
        self.polls[doc] = 0
        self.log.append(("put", doc, "7,500" in body))

    def searchable(self, doc, figure):
        self.polls[doc] += 1
        return self.polls[doc] > self.lag and figure in self.bodies[doc]

    def ask(self, question):
        self.log.append(("ask", question))
        figure = "7,500" if "7,500" in self.bodies["a-faq"] else "5,000"
        return story.Reply(text=f"The limit is USD {figure} [1].", cited=["Daily limit"], ttft_ms=900.0)

    def clock(self):
        self.ticks += 1
        return self.ticks * 0.1

    def sleep(self, seconds):
        pass


def run(world, **kw):
    return story.tell_story(ask=world.ask, put=world.put, searchable=world.searchable, originals=ORIGINALS,
                            say=lambda text: None, clock=world.clock, sleep=world.sleep, **kw)


def test_the_answer_changes_after_the_edit_and_the_numbers_say_so():
    world = World()

    numbers = run(world)

    assert numbers["before_states_old"] and not numbers["before_states_new"]
    assert numbers["after_states_new"] and not numbers["after_states_old"]
    assert numbers["seconds_to_searchable"] > 0 and numbers["ttft_ms_before"] == 900.0


def test_the_edit_is_made_between_the_two_questions_and_both_articles_are_edited():
    world = World()

    run(world)

    kinds = [(e[0], e[2] if e[0] == "put" else None) for e in world.log]
    first_ask, second_ask = [i for i, e in enumerate(world.log) if e[0] == "ask"]
    edits = [i for i, e in enumerate(world.log) if e[0] == "put" and e[2]]
    assert len(edits) == 2 and first_ask < min(edits) and max(edits) < second_ask, kinds


def test_the_original_articles_are_put_back_at_the_end():
    world = World()

    run(world)

    assert world.bodies == ORIGINALS


def test_the_original_articles_are_put_back_even_when_the_index_never_catches_up():
    world = World(lag=10**9)

    with pytest.raises(TimeoutError):
        run(world, timeout_s=1.0)

    assert world.bodies == ORIGINALS


def test_a_reply_is_read_from_a_server_sent_stream():
    lines = [
        "event: status", 'data: {"state": "retrieving"}', "",
        "event: token", 'data: {"text": "The limit is USD "}', "",
        "event: token", 'data: {"text": "7,500 [1]."}', "",
        ": heartbeat", "",
        "event: citations", 'data: {"citations": [{"n": 1, "title": "Daily limit"}]}', "",
        "event: done",
        'data: {"abstained": false, "ttft_ms": 812.5, "data_as_of": "2026-11-18T10:00:00+00:00"}',
    ]
    transport = httpx.MockTransport(lambda request: httpx.Response(
        200, content="\n".join(lines).encode(), headers={"content-type": "text/event-stream"}))
    seen = []

    with httpx.Client(base_url="http://api", transport=transport) as client:
        reply = story.ask_sse(client, "q", seen.append)

    assert reply.text == "The limit is USD 7,500 [1]." and seen == ["The limit is USD ", "7,500 [1]."]
    assert reply.cited == ["Daily limit"] and reply.ttft_ms == 812.5 and not reply.abstained


def test_a_retract_leaves_the_user_with_the_abstention():
    lines = ["event: token", 'data: {"text": "USD 8,000 [1]."}', "",
             "event: retract", 'data: {"text": "I could not find it.", "reason": "ungrounded"}', "",
             "event: done", 'data: {"abstained": true, "ttft_ms": 1.0}']
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content="\n".join(lines).encode()))

    with httpx.Client(base_url="http://api", transport=transport) as client:
        reply = story.ask_sse(client, "q", lambda piece: None)

    assert reply.text == "I could not find it." and reply.abstained


def test_the_index_check_finds_a_figure_in_a_chunk_of_the_document_and_not_in_another_one():
    from qdrant_client import QdrantClient, models

    client = QdrantClient(":memory:")
    params = models.VectorParams(size=2, distance=models.Distance.COSINE)
    client.create_collection("kb_live", vectors_config=params)

    def point(i, vector, doc, text):
        return models.PointStruct(id=i, vector=vector, payload={"doc_id": doc, "text": text})

    client.upsert("kb_live", [
        point(1, [1, 0], "a-faq", "limit USD 7,500"),
        point(2, [0, 1], "a-faq", "scope: personal"),
        point(3, [1, 1], "b-policy", "limit USD 5,000"),
    ])

    searchable = story.qdrant_searchable(client)

    assert searchable("a-faq", "7,500") and not searchable("a-faq", "5,000")
    assert searchable("b-policy", "5,000") and not searchable("b-policy", "7,500")
    assert not searchable("missing-doc", "5,000")


def test_an_error_event_is_shown_instead_of_an_empty_answer():
    lines = ["event: status", 'data: {"state": "retrieving"}', "",
             "event: error", 'data: {"code": "model_unavailable"}']
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content="\n".join(lines).encode()))
    seen = []

    with httpx.Client(base_url="http://api", transport=transport) as client:
        reply = story.ask_sse(client, "q", seen.append)

    assert reply.text == "[error: model_unavailable]" and reply.abstained and seen == [reply.text]
