"""Sparse vectors for the lexical side of hybrid search: hashed term frequencies (PLAN.md §5.1).

Qdrant applies IDF on its side (``Modifier.IDF``), so the client only sends term frequencies. Tokens are
accent-folded and lowercased; stemming is the one thing Postgres' ``tsvector`` does that this does not.
"""
import re
import unicodedata
import zlib
from collections import Counter

_TOKEN = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return _TOKEN.findall(folded.lower())


def sparse_vector(text: str) -> tuple[list[int], list[float]]:
    counts: Counter[int] = Counter(zlib.crc32(t.encode()) & 0x7FFFFFFF for t in tokenize(text))
    indices = sorted(counts)
    return indices, [float(counts[i]) for i in indices]
