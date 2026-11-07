"""Chat types shared by the ChatModel port, its adapters and the RAG use case (PLAN.md §3.8, ADR-6)."""
import re
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True, slots=True)
class ChatChunk:
    """One streamed piece. Text chunks carry ``text``; the last chunk also carries the token usage."""
    text: str = ""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    model: str | None = None


class ChatError(Exception):
    """The model call failed. ``code`` is safe to show to a client; ``message`` is for logs."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code, self.message = code, message


_SPANISH_MARKS = re.compile(r"[¿¡ñáéíóú]", re.IGNORECASE)
_SPANISH_WORDS = frozenset(
    "el la los las un una de del que qué cuál cuánto cómo es son en con por para mi mis su sus me se "
    "tiene tienen puedo hay y o al lo".split()
)
_ENGLISH_WORDS = frozenset(
    "the a an of what how much is are do does can i my your for to in on with and or".split()
)


def detect_locale(text: str) -> Literal["es", "en"]:
    """Spanish or English, enough to pick the KB language and the answer language (PLAN §5.3)."""
    if _SPANISH_MARKS.search(text):
        return "es"
    words = re.findall(r"[a-z]+", text.lower())
    spanish = sum(w in _SPANISH_WORDS for w in words)
    english = sum(w in _ENGLISH_WORDS for w in words)
    return "es" if spanish > english else "en"
