"""Figure-consistency check: does every number in the answer appear in the sources? (PLAN.md §5.3)

In this domain (fees, limits, deadlines) the way a generated answer goes wrong is a wrong figure, and a
wrong figure is checkable without a model: $0, deterministic, no latency. It cannot judge sentences that
contain no figure; an NLI verifier (optional, ONNX on CPU) covers those when it is wired in.
"""
import re
from collections.abc import Sequence

_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
# A citation marker: `[1]`, or the full-width `【1】` (also `【1†L2-L4】`) that gpt-oss writes by itself even
# when the prompt asks for ASCII brackets. Measured on 30 questions: 8 good English answers were retracted
# as "uncited" because only `[1]` counted.
CITATION = re.compile(r"\[(\d+)\]|【(\d+)(?:†[^】]*)?】")


def citation_numbers(text: str) -> set[int]:
    """The source numbers an answer cites, whichever marker form it used."""
    return {int(a or b) for a, b in CITATION.findall(text)}


def figures(text: str) -> set[str]:
    """Numbers in ``text`` without separators: ``5.000`` = ``5,000`` and ``1,5`` = ``1.5``."""
    return {re.sub(r"[.,]", "", n) for n in _NUMBER.findall(text)}


def split_claims(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_END.split(text.strip()) if s.strip()]


def unsupported_claims(answer: str, sources: Sequence[str]) -> list[str]:
    """Sentences of ``answer`` that state a figure none of the ``sources`` states."""
    evidence: set[str] = set()
    for source in sources:
        evidence |= figures(source)
    return [claim for claim in split_claims(answer) if figures(_without_citations(claim)) - evidence]


def _without_citations(claim: str) -> str:
    return CITATION.sub("", claim)
