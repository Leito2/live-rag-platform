"""Freshness probe core (PLAN.md §4.5): how long until an edit is *retrievable* through a real search.

Pure orchestration: the caller injects the Admin API call, one search function per index, and the clock.
"""
import math
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

DOC_ID = "freshness-probe"


@dataclass(frozen=True)
class Measurement:
    doc_id: str
    doc_version: int
    index_name: str
    ts_commit: datetime
    ts_retrievable: datetime

    @property
    def seconds(self) -> float:
        return (self.ts_retrievable - self.ts_commit).total_seconds()


def measure_once(
    *,
    put: Callable[[str, str], int],
    searchers: Mapping[str, Callable[[str], bool]],
    now: Callable[[], datetime],
    sleep: Callable[[float], None],
    timeout_s: float = 30.0,
    poll_s: float = 0.1,
    doc_id: str = DOC_ID,
) -> list[Measurement]:
    """Edit the marker article with a fresh token, then poll each index until the token is found.

    The marker is the same article edited every time, so it also exercises the 'edited' path and does not
    grow the index. Indexes that miss the timeout are simply absent from the result.
    """
    token = f"FRESHNESS-{uuid.uuid4()}"
    version = put(doc_id, f"## Probe\nmarker {token} end\n")
    ts_commit = now()
    pending, found = dict(searchers), []
    waited = 0.0
    while pending and waited <= timeout_s:
        for name, search in list(pending.items()):
            if search(token):
                found.append(Measurement(doc_id, version, name, ts_commit, now()))
                del pending[name]
        if pending:
            sleep(poll_s)
            waited += poll_s
    return found


def percentile(values: Sequence[float], p: float) -> float:
    """Nearest-rank percentile: the smallest value with at least p% of the data at or below it."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]
