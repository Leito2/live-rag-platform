"""Figure-consistency check: does every number in the answer appear in the sources? (PLAN.md §5.3)

In this domain (fees, limits, deadlines) the way a generated answer goes wrong is a wrong figure, and a
wrong figure is checkable without a model: $0, deterministic, no latency. It cannot judge sentences that
contain no figure; an NLI verifier (optional, ONNX on CPU) covers those when it is wired in.
"""
import re
from collections.abc import Sequence

_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
# "5 000" (a space, a no-break space or a narrow no-break space as thousands separator) is one number
_SPACED_NUMBER = re.compile(r"\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_LIST = r"\d+(?:\s*[,;]\s*\d+)*"
# A citation marker: `[1]`, a group `[1, 2]`, or the full-width `【1】` (also `【1†L2-L4】`) that gpt-oss
# writes by itself even when the prompt asks for ASCII brackets. Measured on 30 questions: 8 good English
# answers were retracted as "uncited" because only `[1]` counted; on another 30, a `[4, 5]` did the same.
CITATION = re.compile(rf"\[({_LIST})\]|【({_LIST})(?:†[^】]*)?】")


def citation_numbers(text: str) -> set[int]:
    """The source numbers an answer cites, whichever marker form it used."""
    return {int(n) for a, b in CITATION.findall(text) for n in re.findall(r"\d+", a or b)}


def figures(text: str, *, join_spaces: bool = True) -> set[str]:
    """Numbers in ``text`` without separators: ``5.000`` = ``5,000`` = ``5 000`` and ``1,5`` = ``1.5``.

    With ``join_spaces=False`` a space is never a thousands separator: ``5 000`` is the numbers 5 and 000."""
    found: set[str] = set()
    if join_spaces:
        found |= {re.sub(r"\D", "", n) for n in _SPACED_NUMBER.findall(text)}
        text = _SPACED_NUMBER.sub(" ", text)
    return found | {re.sub(r"[.,]", "", n) for n in _NUMBER.findall(text)}


def split_claims(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_END.split(text.strip()) if s.strip()]


def unsupported_claims(answer: str, sources: Sequence[str]) -> list[str]:
    """Sentences of ``answer`` that state a figure none of the ``sources`` states."""
    evidence: set[str] = set()
    for source in sources:
        evidence |= figures(source) | figures(source, join_spaces=False)  # a source may say "2 100" as two
    return [claim for claim in split_claims(answer) if figures(_without_citations(claim)) - evidence]


def _without_citations(claim: str) -> str:
    return CITATION.sub("", claim)
