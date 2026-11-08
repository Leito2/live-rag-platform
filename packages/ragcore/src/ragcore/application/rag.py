"""Basic RAG as a stream of events: retrieve, generate with citations, abstain without sources (PLAN.md §5).

M4 version: one retrieval, one generation. M5 replaces the body with the LangGraph agent (grade, rewrite,
groundedness, retract) and keeps this event contract, so the API and the UI do not change.
"""
import asyncio
import re
import time
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing

from ragcore.application.retrieval import retrieve
from ragcore.domain.chat import ChatChunk, ChatError, ChatMessage, detect_locale
from ragcore.domain.contracts import AskRequest, SSEEvent, StreamEvent
from ragcore.domain.search import SearchHit
from ragcore.ports import ChatModel, Embedder, VectorIndex

ABSTENTION = {
    "es": "No encontré información sobre eso en la base de conocimiento.",
    "en": "I could not find information about that in the knowledge base.",
}
_SYSTEM = {
    "es": (
        "Eres el asistente de ayuda de un banco. Responde SOLO con la información de las fuentes numeradas. "
        "Cita cada dato con su número entre corchetes, por ejemplo [1]. Si las fuentes no contienen la "
        "respuesta, dilo explícitamente en lugar de inventarla. Responde en español, breve y directo."
    ),
    "en": (
        "You are a bank's help assistant. Answer ONLY with the information in the numbered sources. "
        "Cite every fact with its number in square brackets, for example [1]. If the sources do not contain "
        "the answer, say so explicitly instead of making it up. Answer in English, briefly and directly."
    ),
}
_CITATION = re.compile(r"\[(\d+)\]")


def build_messages(question: str, hits: list[SearchHit], locale: str) -> list[ChatMessage]:
    sources = "\n\n".join(f"[{n}] {h.chunk.text}" for n, h in enumerate(hits, start=1))
    label = "Fuentes" if locale == "es" else "Sources"
    ask_label = "Pregunta" if locale == "es" else "Question"
    return [
        ChatMessage("system", _SYSTEM[locale]),
        ChatMessage("user", f"{label}:\n{sources}\n\n{ask_label}: {question}"),
    ]


def source_tags(hits: list[SearchHit]) -> list[str]:
    """The documents an answer is built from, once each and in rank order: its cache tags (ADR-0003)."""
    return list(dict.fromkeys(h.chunk.doc_id for h in hits))


def cited_sources(text: str, hits: list[SearchHit]) -> list[int]:
    numbers = {int(n) for n in _CITATION.findall(text)}
    return sorted(n for n in numbers if 1 <= n <= len(hits))


def _citation(n: int, hit: SearchHit, source_url: Callable[[str], str | None] | None) -> dict:
    chunk = hit.chunk
    return {
        "n": n,
        "doc_id": chunk.doc_id,
        "title": chunk.title,
        "updated_at": chunk.updated_at.isoformat(),
        "url": source_url(chunk.doc_id) if source_url else None,
    }


async def ask(
    request: AskRequest,
    *,
    embedder: Embedder,
    index: VectorIndex,
    chat: ChatModel,
    k: int = 5,
    max_tokens: int | None = None,
    clock: Callable[[], float] = time.perf_counter,
    source_url: Callable[[str], str | None] | None = None,
) -> AsyncIterator[StreamEvent]:
    started = clock()
    locale = request.locale or detect_locale(request.question)
    yield StreamEvent(SSEEvent.STATUS, {"state": "retrieving"})
    hits = await asyncio.to_thread(
        retrieve, request.question, embedder=embedder, index=index, k=k, locale=locale,
        product=request.product,
    )
    retrieved = clock()
    retrieve_ms = (retrieved - started) * 1000

    if not hits:
        yield StreamEvent(SSEEvent.TOKEN, {"text": ABSTENTION[locale]})
        yield StreamEvent(SSEEvent.CITATIONS, {"citations": []})
        total_ms = (clock() - started) * 1000
        yield StreamEvent(SSEEvent.DONE, {"abstained": True, "tokens_in": 0, "tokens_out": 0, "model": None,
                                          "retrieve_ms": retrieve_ms, "ttft_ms": retrieve_ms,
                                          "total_ms": total_ms})
        return

    yield StreamEvent(SSEEvent.STATUS, {"state": "generating"})
    text, ttft_ms, usage = "", None, ChatChunk()
    try:
        async with aclosing(chat.stream(build_messages(request.question, hits, locale),
                                        max_tokens=max_tokens, tags=source_tags(hits))) as stream:
            async for piece in stream:
                if piece.prompt_tokens is not None or piece.completion_tokens is not None:
                    usage = piece
                if not piece.text:
                    continue
                if ttft_ms is None:
                    ttft_ms = (clock() - started) * 1000
                text += piece.text
                yield StreamEvent(SSEEvent.TOKEN, {"text": piece.text})
    except ChatError as error:
        yield StreamEvent(SSEEvent.ERROR, {"code": error.code})
        return

    citations = [_citation(n, hits[n - 1], source_url) for n in cited_sources(text, hits)]
    yield StreamEvent(SSEEvent.CITATIONS, {"citations": citations})
    total_ms = (clock() - started) * 1000
    yield StreamEvent(SSEEvent.DONE, {
        "abstained": False, "tokens_in": usage.prompt_tokens, "tokens_out": usage.completion_tokens,
        "model": usage.model, "retrieve_ms": retrieve_ms, "ttft_ms": ttft_ms, "total_ms": total_ms,
    })
