"""Seam 2 (M4): the basic RAG use case as a stream of events (PLAN.md §5.4), with fake adapters."""
from datetime import UTC, datetime

import pytest

from ragcore.application.rag import ABSTENTION, ask
from ragcore.domain.chat import ChatChunk, ChatError, detect_locale
from ragcore.domain.chunks import Chunk
from ragcore.domain.contracts import AskRequest, SSEEvent
from ragcore.domain.search import SearchHit

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)


def hit(doc_id, text="el límite diario es USD 5.000", title="Transferencias", updated=NOW):
    return SearchHit(Chunk(doc_id, 0, 1, title, text, "es", "transfers", updated), 1.0)


class FakeEmbedder:
    dim = 2

    def embed_query(self, text):
        return [1.0, 0.0]


class FakeIndex:
    def __init__(self, hits):
        self.hits, self.queries = hits, []

    def search(self, query):
        self.queries.append(query)
        return self.hits


class FakeChat:
    def __init__(self, pieces, fail_after=None):
        self.pieces, self.fail_after = pieces, fail_after
        self.calls, self.closed = [], False

    async def stream(self, messages, *, max_tokens=None, tags=()):
        self.calls.append(list(messages))
        self.tags = list(tags)
        try:
            for i, piece in enumerate(self.pieces):
                if self.fail_after is not None and i == self.fail_after:
                    raise ChatError("provider_unavailable", "boom")
                yield ChatChunk(text=piece)
            yield ChatChunk(prompt_tokens=120, completion_tokens=len(self.pieces), model="mock-fast")
        finally:
            self.closed = True


async def collect(stream):
    return [event async for event in stream]


def names(events):
    return [e.name for e in events]


ANSWER = ("El límite es ", "USD 5.000 [1].")


async def run(question="¿Cuál es el límite diario?", hits=None, pieces=ANSWER, **kw):
    index = FakeIndex([hit("transfers-daily_limit-faq-es")] if hits is None else hits)
    chat = FakeChat(list(pieces), kw.pop("fail_after", None))
    ticks = iter(float(i) for i in range(100))
    events = await collect(
        ask(AskRequest(question=question, **kw), embedder=FakeEmbedder(), index=index, chat=chat,
            clock=lambda: next(ticks))
    )
    return events, index, chat


async def test_the_answer_streams_status_tokens_citations_and_done_in_order():
    events, _, _ = await run()

    assert names(events) == [SSEEvent.STATUS, SSEEvent.STATUS, SSEEvent.TOKEN, SSEEvent.TOKEN,
                             SSEEvent.CITATIONS, SSEEvent.DONE]
    assert [e.data["state"] for e in events if e.name == SSEEvent.STATUS] == ["retrieving", "generating"]
    streamed = "".join(e.data["text"] for e in events if e.name == SSEEvent.TOKEN)
    assert streamed == "El límite es USD 5.000 [1]."


async def test_only_the_sources_the_answer_cites_are_returned_as_citations():
    hits = [hit("a", title="A"), hit("b", title="B"), hit("c", title="C")]

    events, _, _ = await run(hits=hits, pieces=("Según [3] y [1].",))

    citations = next(e for e in events if e.name == SSEEvent.CITATIONS).data["citations"]
    assert [(c["n"], c["doc_id"], c["title"]) for c in citations] == [(1, "a", "A"), (3, "c", "C")]
    assert citations[0]["updated_at"] == NOW.isoformat()


async def test_a_citation_to_a_source_that_does_not_exist_is_ignored():
    events, _, _ = await run(hits=[hit("a")], pieces=("Dato [1] y dato [7].",))

    citations = next(e for e in events if e.name == SSEEvent.CITATIONS).data["citations"]
    assert [c["n"] for c in citations] == [1]


async def test_the_prompt_numbers_the_sources_and_forbids_answering_beyond_them():
    _, _, chat = await run(hits=[hit("a", text="texto uno"), hit("b", text="texto dos")])

    system, user = chat.calls[0]
    assert system.role == "system" and "solo" in system.content.lower()
    assert "[1]" in user.content and "texto uno" in user.content and "[2]" in user.content
    assert "¿Cuál es el límite diario?" in user.content


async def test_without_any_source_it_abstains_and_never_calls_the_model():
    events, _, chat = await run(hits=[])

    assert chat.calls == []
    assert names(events)[-1] == SSEEvent.DONE
    assert "".join(e.data["text"] for e in events if e.name == SSEEvent.TOKEN) == ABSTENTION["es"]
    assert next(e for e in events if e.name == SSEEvent.CITATIONS).data["citations"] == []
    assert events[-1].data["abstained"] is True


async def test_the_question_language_picks_the_kb_locale_unless_the_request_forces_one():
    _, index, _ = await run(question="What is the daily transfer limit?", hits=[])
    assert index.queries[0].locale == "en"

    _, index, _ = await run(question="What is the daily transfer limit?", hits=[], locale="es")
    assert index.queries[0].locale == "es"


async def test_done_reports_usage_and_latencies_measured_with_the_clock():
    events, _, _ = await run()

    done = events[-1].data
    assert (done["tokens_in"], done["tokens_out"], done["model"]) == (120, 2, "mock-fast")
    assert done["abstained"] is False
    # clock ticks: start=0, retrieved=1, first token=2, end=3 -> 1 s each
    assert (done["retrieve_ms"], done["ttft_ms"], done["total_ms"]) == (1000.0, 2000.0, 3000.0)


async def test_a_model_failure_ends_the_stream_with_an_error_event_and_no_done():
    events, _, chat = await run(pieces=("a", "b", "c"), fail_after=1)

    assert events[-1].name == SSEEvent.ERROR
    assert events[-1].data["code"] == "provider_unavailable"
    assert SSEEvent.DONE not in names(events) and SSEEvent.CITATIONS not in names(events)
    assert chat.closed


async def test_stopping_early_closes_the_model_stream_so_the_generation_is_cancelled():
    chat = FakeChat(["a", "b", "c", "d"])
    stream = ask(AskRequest(question="¿Cuál es el límite?"), embedder=FakeEmbedder(),
                 index=FakeIndex([hit("a")]), chat=chat)

    async for event in stream:
        if event.name == SSEEvent.TOKEN:
            break
    await stream.aclose()

    assert chat.closed


def test_language_detection_is_enough_for_the_two_supported_languages():
    assert detect_locale("¿Cuál es el límite diario?") == "es"
    assert detect_locale("cuanto cuesta enviar dinero al exterior") == "es"
    assert detect_locale("What is the daily limit for transfers?") == "en"
    assert detect_locale("card replacement fee") == "en"


async def test_the_generation_call_is_tagged_with_the_documents_it_was_built_from():
    hits = [hit("a-es"), hit("b-es"), hit("a-es")]

    _, _, chat = await run(hits=hits)

    assert chat.tags == ["a-es", "b-es"]
