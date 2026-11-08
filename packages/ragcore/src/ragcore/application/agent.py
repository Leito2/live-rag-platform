"""The agentic RAG graph (PLAN.md §5.3): retrieve, grade, rewrite, generate, check groundedness, abstain.

    start -> retrieve -> grade -> relevant? -yes-> generate -> check -> finish
                          ^          | no
                          |          v
                       rewrite <- (once) / abstain -> finish

It keeps the event contract of the basic ``rag.ask`` (status, token, citations, retract, done, error), so
the API and the UI do not change. Answer tokens are streamed *before* the groundedness check; if the check
fails a ``retract`` event takes the text back (ADR-0005). LangGraph runs the control flow; nodes write their
events with ``get_stream_writer`` and cancelling the consumer cancels the node that is running.
"""
import asyncio
import json
import re
import time
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from dataclasses import dataclass
from typing import TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph

from ragcore.application.rag import ABSTENTION, build_messages, cited_sources, source_tags
from ragcore.application.retrieval import retrieve
from ragcore.domain.chat import ChatChunk, ChatError, ChatMessage, detect_locale
from ragcore.domain.contracts import AskRequest, SSEEvent, StreamEvent
from ragcore.domain.grounding import unsupported_claims
from ragcore.domain.search import SearchHit
from ragcore.ports import ChatModel, Embedder, VectorIndex

_GRADE_SYSTEM = (
    "You decide which numbered sources help answer the user's question. "
    'Reply with JSON only, like {"relevant": [1, 3]}, listing the numbers of the useful sources '
    "(an empty list if none is useful). No explanation."
)
_REWRITE_SYSTEM = (
    "Rewrite the user's question as a short search query for a bank help center. Use different words "
    "(synonyms, the official term for the product or fee). Reply with the query only, in the same language."
)
_JSON_OBJECT = re.compile(r"\{.*?\}|\[.*?\]", re.DOTALL)


@dataclass(frozen=True)
class AgentConfig:
    k: int = 5
    max_rewrites: int = 1
    grade: bool = True
    verify: bool = True  # the figure-consistency check; switchable to measure its cost and benefit
    max_tokens: int | None = None


class _State(TypedDict, total=False):
    query: str
    rewrites: int
    hits: list[SearchHit]
    relevant: list[SearchHit]
    text: str
    reason: str | None
    cited: list[int]


@dataclass
class _Run:
    """Per-request measurements; becomes the ``done`` event."""
    started: float
    tokens_in: int = 0
    tokens_out: int = 0
    model: str | None = None
    retrieve_ms: float = 0.0
    ttft_ms: float | None = None
    grade_failures: int = 0
    retrieved: int = 0

    def add_usage(self, piece: ChatChunk) -> None:
        self.tokens_in += piece.prompt_tokens or 0
        self.tokens_out += piece.completion_tokens or 0
        self.model = piece.model or self.model


def parse_relevant(reply: str, count: int) -> list[int] | None:
    """Numbers from a ``{"relevant": [...]}`` reply (or a bare list); ``None`` if it cannot be read."""
    for candidate in _JSON_OBJECT.findall(reply):
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        numbers = value.get("relevant") if isinstance(value, dict) else value
        if isinstance(numbers, list) and all(isinstance(n, int) for n in numbers):
            return sorted({n for n in numbers if 1 <= n <= count})
    return None


def _grade_messages(question: str, hits: list[SearchHit]) -> list[ChatMessage]:
    sources = "\n\n".join(f"[{n}] {h.chunk.text}" for n, h in enumerate(hits, start=1))
    user = f"Sources:\n{sources}\n\nQuestion: {question}"
    return [ChatMessage("system", _GRADE_SYSTEM), ChatMessage("user", user)]


def _rewrite_messages(question: str, previous: str) -> list[ChatMessage]:
    note = "" if previous == question else f"\nPrevious query: {previous}"
    return [ChatMessage("system", _REWRITE_SYSTEM), ChatMessage("user", f"Question: {question}{note}")]


async def _complete(chat: ChatModel, messages: list[ChatMessage], run: _Run, max_tokens: int) -> str:
    text = ""
    async with aclosing(chat.stream(messages, max_tokens=max_tokens)) as stream:
        async for piece in stream:
            run.add_usage(piece)
            text += piece.text
    return text


def _build_graph(
    request: AskRequest, locale: str, *, embedder: Embedder, index: VectorIndex, chat: ChatModel,
    config: AgentConfig, run: _Run, clock: Callable[[], float],
    source_url: Callable[[str], str | None] | None,
):
    def emit(name: SSEEvent, **data) -> None:
        get_stream_writer()(StreamEvent(name, data))

    def citation(n: int, hit: SearchHit) -> dict:
        chunk = hit.chunk
        return {"n": n, "doc_id": chunk.doc_id, "title": chunk.title,
                "updated_at": chunk.updated_at.isoformat(),
                "url": source_url(chunk.doc_id) if source_url else None}

    async def retrieve_node(state: _State) -> _State:
        emit(SSEEvent.STATUS, state="retrieving")
        started = clock()
        hits = await asyncio.to_thread(
            retrieve, state["query"], embedder=embedder, index=index, k=config.k, locale=locale,
            product=request.product,
        )
        run.retrieve_ms += (clock() - started) * 1000
        run.retrieved = len(hits)
        return {"hits": hits}

    async def grade_node(state: _State) -> _State:
        hits = state["hits"]
        if not config.grade or not hits:
            return {"relevant": hits}
        emit(SSEEvent.STATUS, state="grading")
        reply = await _complete(chat, _grade_messages(request.question, hits), run, max_tokens=64)
        kept = parse_relevant(reply, len(hits))
        if kept is None:  # unreadable reply: keep everything rather than abstain because of a formatting slip
            run.grade_failures += 1
            return {"relevant": hits}
        return {"relevant": [hits[n - 1] for n in kept]}

    def after_grade(state: _State) -> str:
        if state["relevant"]:
            return "generate"
        return "rewrite" if state["rewrites"] < config.max_rewrites else "abstain"

    async def rewrite_node(state: _State) -> _State:
        emit(SSEEvent.STATUS, state="rewriting")
        reply = await _complete(chat, _rewrite_messages(request.question, state["query"]), run, max_tokens=48)
        query = reply.strip().splitlines()[0].strip(" \"'") if reply.strip() else ""
        return {"query": query or state["query"], "rewrites": state["rewrites"] + 1}

    async def generate_node(state: _State) -> _State:
        emit(SSEEvent.STATUS, state="generating")
        text = ""
        messages = build_messages(request.question, state["relevant"], locale)
        sources = source_tags(state["relevant"])
        async with aclosing(chat.stream(messages, max_tokens=config.max_tokens, tags=sources)) as stream:
            async for piece in stream:
                run.add_usage(piece)
                if not piece.text:
                    continue
                if run.ttft_ms is None:
                    run.ttft_ms = (clock() - run.started) * 1000
                text += piece.text
                emit(SSEEvent.TOKEN, text=piece.text)
        return {"text": text}

    def check_node(state: _State) -> _State:
        relevant, text = state["relevant"], state["text"]
        cited = cited_sources(text, relevant)
        reason = None
        if config.verify:
            emit(SSEEvent.STATUS, state="checking")
        if not cited:
            reason = "uncited"
        elif config.verify and unsupported_claims(text, [h.chunk.text for h in relevant]):
            reason = "ungrounded"
        if reason:
            emit(SSEEvent.RETRACT, text=ABSTENTION[locale], reason=reason)
            emit(SSEEvent.CITATIONS, citations=[])
            return {"reason": reason, "cited": []}
        emit(SSEEvent.CITATIONS, citations=[citation(n, relevant[n - 1]) for n in cited])
        return {"reason": None, "cited": cited}

    def abstain_node(state: _State) -> _State:
        run.ttft_ms = (clock() - run.started) * 1000
        emit(SSEEvent.TOKEN, text=ABSTENTION[locale])
        emit(SSEEvent.CITATIONS, citations=[])
        return {"reason": "no_relevant_sources", "cited": []}

    def finish_node(state: _State) -> _State:
        cited = [state["relevant"][n - 1] for n in state.get("cited", [])]
        as_of = max((h.chunk.updated_at for h in cited), default=None)
        emit(
            SSEEvent.DONE,
            abstained=state.get("reason") is not None, reason=state.get("reason"),
            tokens_in=run.tokens_in, tokens_out=run.tokens_out, model=run.model,
            retrieve_ms=run.retrieve_ms, ttft_ms=run.ttft_ms, total_ms=(clock() - run.started) * 1000,
            rewrites=state["rewrites"], retrieved=run.retrieved, relevant=len(state["relevant"]),
            grade_failures=run.grade_failures, data_as_of=as_of.isoformat() if as_of else None,
        )
        return {}

    graph = StateGraph(_State)
    for name, node in [("retrieve", retrieve_node), ("grade", grade_node), ("rewrite", rewrite_node),
                       ("generate", generate_node), ("check", check_node), ("abstain", abstain_node),
                       ("finish", finish_node)]:
        graph.add_node(name, node)
    graph.add_edge(START, "retrieve")
    graph.add_edge("retrieve", "grade")
    graph.add_conditional_edges("grade", after_grade, ["generate", "rewrite", "abstain"])
    graph.add_edge("rewrite", "retrieve")
    graph.add_edge("generate", "check")
    graph.add_edge("check", "finish")
    graph.add_edge("abstain", "finish")
    graph.add_edge("finish", END)
    return graph.compile()


async def ask_agent(
    request: AskRequest,
    *,
    embedder: Embedder,
    index: VectorIndex,
    chat: ChatModel,
    config: AgentConfig | None = None,
    clock: Callable[[], float] = time.perf_counter,
    source_url: Callable[[str], str | None] | None = None,
) -> AsyncIterator[StreamEvent]:
    config = config or AgentConfig()
    locale = request.locale or detect_locale(request.question)
    run = _Run(started=clock())
    graph = _build_graph(request, locale, embedder=embedder, index=index, chat=chat, config=config,
                         run=run, clock=clock, source_url=source_url)
    initial: _State = {"query": request.question, "rewrites": 0, "hits": [], "relevant": []}
    try:
        async with aclosing(graph.astream(initial, stream_mode="custom")) as stream:
            async for event in stream:
                yield event
    except ChatError as error:
        yield StreamEvent(SSEEvent.ERROR, {"code": error.code})
