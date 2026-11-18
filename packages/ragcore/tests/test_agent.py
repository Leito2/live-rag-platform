"""Seam 2 (M5): the agentic graph: retrieve, grade, rewrite, generate, check groundedness, abstain or retract.

Fake adapters; the chat model is scripted per kind of call, so each test reads as a story about one path.
"""
from datetime import UTC, datetime

import pytest

pytest.importorskip("langgraph")

from ragcore.application.agent import AgentConfig, ask_agent  # noqa: E402
from ragcore.application.rag import ABSTENTION  # noqa: E402
from ragcore.domain.chat import ChatChunk, ChatError  # noqa: E402
from ragcore.domain.chunks import Chunk  # noqa: E402
from ragcore.domain.contracts import AskRequest, SSEEvent  # noqa: E402
from ragcore.domain.search import SearchHit  # noqa: E402

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)


def hit(doc_id, text, title="T"):
    return SearchHit(Chunk(doc_id, 0, 1, title, text, "es", "transfers", NOW), 1.0)


LIMIT = hit("limit", "El límite diario de transferencias es USD 5.000.", "Límite")
FEE = hit("fee", "La comisión internacional es 2%.", "Comisión")
NOISE = hit("noise", "El horario de atención es de 9 a 18.", "Horario")


class FakeEmbedder:
    dim = 2

    def embed_query(self, text):
        return [1.0, 0.0]


class FakeIndex:
    """Returns a different result list per search call (first search, search after a rewrite, ...)."""

    def __init__(self, *results):
        self.results, self.queries = list(results), []

    def search(self, query):
        self.queries.append(query.text)
        return self.results[min(len(self.queries), len(self.results)) - 1]


class ScriptedChat:
    """Replies in call order. A reply is a string (streamed in two pieces) or a ChatError to raise."""

    def __init__(self, *replies):
        self.replies, self.calls, self.closed, self.tags = list(replies), [], 0, []

    async def stream(self, messages, *, max_tokens=None, tags=()):
        self.calls.append(list(messages))
        self.tags.append(list(tags))
        reply = self.replies[len(self.calls) - 1]
        try:
            if isinstance(reply, ChatError):
                raise reply
            half = len(reply) // 2
            for piece in (reply[:half], reply[half:]):
                if piece:
                    yield ChatChunk(text=piece)
            yield ChatChunk(prompt_tokens=10, completion_tokens=4, model="mock")
        finally:
            self.closed += 1


def kind(messages):
    system = messages[0].content.lower()
    if "json" in system:
        return "grade"
    if "search query" in system:
        return "rewrite"
    return "generate"


async def run(index, chat, question="¿Cuál es el límite diario?", config=None, **kw):
    ticks = iter(float(i) for i in range(1000))
    stream = ask_agent(AskRequest(question=question, **kw), embedder=FakeEmbedder(), index=index, chat=chat,
                       config=config, clock=lambda: next(ticks))
    return [event async for event in stream]


def names(events):
    return [e.name for e in events]


def states(events):
    return [e.data["state"] for e in events if e.name == SSEEvent.STATUS]


def text_of(events):
    return "".join(e.data["text"] for e in events if e.name == SSEEvent.TOKEN)


GOOD = "El límite diario es USD 5.000 [1]."


async def test_happy_path_walks_every_stage_and_cites_the_source_it_used():
    chat = ScriptedChat('{"relevant": [1, 3]}', GOOD)

    events = await run(FakeIndex([LIMIT, NOISE, FEE]), chat)

    assert states(events) == ["retrieving", "grading", "generating", "checking"]
    assert text_of(events) == GOOD
    assert [kind(c) for c in chat.calls] == ["grade", "generate"]
    citations = next(e for e in events if e.name == SSEEvent.CITATIONS).data["citations"]
    assert [c["doc_id"] for c in citations] == ["limit"]
    assert names(events)[-2:] == [SSEEvent.CITATIONS, SSEEvent.DONE]
    done = events[-1].data
    assert done["abstained"] is False and done["reason"] is None and done["rewrites"] == 0
    assert (done["retrieved"], done["relevant"]) == (3, 2)
    assert done["tokens_in"] == 20 and done["tokens_out"] == 8  # grade + generate
    assert done["data_as_of"] == NOW.isoformat()


async def test_only_the_sources_the_grader_kept_reach_the_generator_renumbered_from_one():
    chat = ScriptedChat('{"relevant": [3]}', "La comisión es 2% [1].")

    events = await run(FakeIndex([LIMIT, NOISE, FEE]), chat)

    prompt = chat.calls[1][1].content
    assert "comisión internacional" in prompt and "horario" not in prompt and "USD 5.000" not in prompt
    citations = next(e for e in events if e.name == SSEEvent.CITATIONS).data["citations"]
    assert [(c["n"], c["doc_id"]) for c in citations] == [(1, "fee")]


async def test_when_nothing_is_relevant_it_rewrites_the_query_once_and_searches_again():
    chat = ScriptedChat('{"relevant": []}', "daily transfer limit usd", '{"relevant": [1]}', GOOD)
    index = FakeIndex([NOISE], [LIMIT])

    events = await run(index, chat)

    assert [kind(c) for c in chat.calls] == ["grade", "rewrite", "grade", "generate"]
    assert index.queries == ["¿Cuál es el límite diario?", "daily transfer limit usd"]
    assert states(events) == ["retrieving", "grading", "rewriting", "retrieving", "grading", "generating",
                              "checking"]
    assert events[-1].data["rewrites"] == 1 and events[-1].data["abstained"] is False


async def test_if_the_rewrite_does_not_help_it_abstains_without_ever_generating():
    chat = ScriptedChat('{"relevant": []}', "another query", '{"relevant": []}')

    events = await run(FakeIndex([NOISE], [NOISE]), chat)

    assert [kind(c) for c in chat.calls] == ["grade", "rewrite", "grade"]
    assert text_of(events) == ABSTENTION["es"]
    assert next(e for e in events if e.name == SSEEvent.CITATIONS).data["citations"] == []
    done = events[-1].data
    assert done["abstained"] is True and done["reason"] == "no_relevant_sources" and done["rewrites"] == 1


async def test_rewrites_are_capped_by_the_configuration():
    chat = ScriptedChat('{"relevant": []}')

    events = await run(FakeIndex([NOISE]), chat, config=AgentConfig(max_rewrites=0))

    assert [kind(c) for c in chat.calls] == ["grade"]
    assert events[-1].data["abstained"] is True


async def test_an_answer_with_a_figure_the_sources_do_not_state_is_retracted():
    chat = ScriptedChat('{"relevant": [1]}', "El límite diario es USD 8.000 [1].")

    events = await run(FakeIndex([LIMIT]), chat)

    assert text_of(events) == "El límite diario es USD 8.000 [1]."  # it was streamed before the check
    retract = next(e for e in events if e.name == SSEEvent.RETRACT)
    assert retract.data["text"] == ABSTENTION["es"] and retract.data["reason"] == "ungrounded"
    assert next(e for e in events if e.name == SSEEvent.CITATIONS).data["citations"] == []
    assert events[-1].data["abstained"] is True and events[-1].data["reason"] == "ungrounded"


async def test_an_answer_that_cites_nothing_is_retracted_even_with_the_figure_check_off():
    chat = ScriptedChat('{"relevant": [1]}', "El límite diario es USD 5.000.")

    events = await run(FakeIndex([LIMIT]), chat, config=AgentConfig(verify=False))

    assert next(e for e in events if e.name == SSEEvent.RETRACT).data["reason"] == "uncited"
    assert "checking" not in states(events)


async def test_an_answer_that_cites_with_full_width_brackets_counts_as_cited_and_is_kept():
    # gpt-oss writes 【1】 on its own; 8 of 11 English answers were retracted as "uncited" for it
    chat = ScriptedChat('{"relevant": [1]}', "El límite diario es USD 5.000 【1】.")

    events = await run(FakeIndex([LIMIT]), chat)

    assert SSEEvent.RETRACT not in names(events)
    citations = next(e for e in events if e.name == SSEEvent.CITATIONS).data["citations"]
    assert [c["doc_id"] for c in citations] == ["limit"] and events[-1].data["abstained"] is False


async def test_a_wrong_figure_is_still_retracted_when_the_citation_is_full_width():
    chat = ScriptedChat('{"relevant": [1]}', "El límite diario es USD 8.000 【1】.")

    events = await run(FakeIndex([LIMIT]), chat)

    assert next(e for e in events if e.name == SSEEvent.RETRACT).data["reason"] == "ungrounded"


async def test_turning_the_figure_check_off_lets_a_wrong_figure_through():
    chat = ScriptedChat('{"relevant": [1]}', "El límite diario es USD 8.000 [1].")

    events = await run(FakeIndex([LIMIT]), chat, config=AgentConfig(verify=False))

    assert SSEEvent.RETRACT not in names(events)  # the cost/benefit of the check is measured by switching it


async def test_grading_can_be_switched_off_and_every_hit_goes_to_the_generator():
    chat = ScriptedChat(GOOD)

    events = await run(FakeIndex([LIMIT, NOISE]), chat, config=AgentConfig(grade=False))

    assert [kind(c) for c in chat.calls] == ["generate"] and "grading" not in states(events)


async def test_an_unreadable_grader_reply_keeps_every_source_and_is_counted():
    chat = ScriptedChat("sure! sources 1 and 2 look fine", GOOD)

    events = await run(FakeIndex([LIMIT, NOISE]), chat)

    assert events[-1].data["relevant"] == 2 and events[-1].data["grade_failures"] == 1


async def test_a_model_failure_ends_the_stream_with_an_error_event():
    chat = ScriptedChat('{"relevant": [1]}', ChatError("provider_unavailable"))

    events = await run(FakeIndex([LIMIT]), chat)

    assert events[-1].name == SSEEvent.ERROR and events[-1].data["code"] == "provider_unavailable"
    assert SSEEvent.DONE not in names(events)


async def test_the_question_language_filters_the_search():
    chat = ScriptedChat('{"relevant": []}')
    index = FakeIndex([])

    await run(index, chat, question="What is the daily limit?", config=AgentConfig(max_rewrites=0))

    assert index.queries == ["What is the daily limit?"]


async def test_stopping_early_cancels_the_generation():
    chat = ScriptedChat('{"relevant": [1]}', GOOD)
    stream = ask_agent(AskRequest(question="¿Cuál es el límite?"), embedder=FakeEmbedder(),
                       index=FakeIndex([LIMIT]), chat=chat)

    async for event in stream:
        if event.name == SSEEvent.TOKEN:
            break
    await stream.aclose()

    assert chat.closed == 2  # the grade call finished, the generate call was closed mid-stream


async def test_only_the_generation_call_is_tagged_and_only_with_the_sources_the_grader_kept():
    chat = ScriptedChat('{"relevant": [1, 3]}', GOOD)

    await run(FakeIndex([LIMIT, NOISE, FEE]), chat)

    assert [kind(c) for c in chat.calls] == ["grade", "generate"]
    assert chat.tags == [[], ["limit", "fee"]]
