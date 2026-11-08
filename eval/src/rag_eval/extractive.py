"""A deterministic stand-in for an LLM: grades by word overlap and answers by quoting the best sources.

It exists so CI can run the whole agent (retrieve, grade, rewrite, generate, check) with no model and no
network, and check the *shape* of the pipeline: answers cite, unanswerable questions abstain with the
standard text, nothing crashes. It says nothing about the quality of a real model; ``make eval-full`` does.
"""
import json
import re
from collections.abc import AsyncIterator, Sequence

from ragcore.domain.chat import ChatChunk, ChatMessage
from ragcore.domain.sparse import tokenize

_SOURCE = re.compile(r"^\[(\d+)\]\s+(.*?)(?=^\[\d+\]\s|\n\n(?:Question|Pregunta):)", re.DOTALL | re.MULTILINE)
_STOPWORDS = frozenset(
    "el la los las un una de del que cual cuanto como es son en con por para mi su se y o al lo a "
    "the of what how much is are do does can i my your for to in on with and or an qual valor tiene "
    "hey oye quick one cuanto".split()
)
RELEVANT_OVERLAP = 0.5


def _content(text: str) -> set[str]:
    return {t for t in tokenize(text) if t not in _STOPWORDS and len(t) > 2}


def _sources(user: str) -> list[tuple[int, str]]:
    return [(int(n), body.strip()) for n, body in _SOURCE.findall(user)]


def _question(user: str) -> str:
    return re.split(r"(?:Question|Pregunta):\s*", user)[-1].strip()


def _overlap(question: set[str], text: str) -> float:
    return len(question & _content(text)) / len(question) if question else 0.0


class ExtractiveChat:
    async def stream(
        self, messages: Sequence[ChatMessage], *, max_tokens: int | None = None, tags: Sequence[str] = ()
    ) -> AsyncIterator[ChatChunk]:
        system, user = messages[0].content, messages[-1].content
        if "JSON" in system:
            reply = self._grade(user)
        elif "search query" in system:
            reply = _question(user)
        else:
            reply = self._answer(user)
        words = reply.split(" ")
        for i, word in enumerate(words):
            yield ChatChunk(text=word if i == 0 else " " + word)
        yield ChatChunk(prompt_tokens=len(user.split()), completion_tokens=len(words), model="extractive")

    @staticmethod
    def _grade(user: str) -> str:
        question = _content(_question(user))
        kept = [n for n, body in _sources(user) if _overlap(question, body) >= RELEVANT_OVERLAP]
        return json.dumps({"relevant": kept})

    @staticmethod
    def _answer(user: str) -> str:
        question = _content(_question(user))
        ranked = sorted(_sources(user), key=lambda s: -_overlap(question, s[1]))[:2]
        return " ".join(f"{re.sub(r'[*#]', '', body).strip()} [{n}]" for n, body in ranked)
