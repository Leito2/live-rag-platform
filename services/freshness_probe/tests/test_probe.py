"""Seam 5 (M2): freshness probe core, with fake time and fake indexes (PLAN.md §4.5)."""
from datetime import UTC, datetime, timedelta

from rag_freshness.probe import measure_once, percentile

T0 = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)


class FakeWorld:
    """Time only moves when the probe sleeps. Each index 'indexes' the token after a fixed delay."""

    def __init__(self, delays: dict[str, float]):
        self.t = 0.0
        self.delays = delays
        self.put_at: float | None = None
        self.token: str | None = None
        self.searched: list[str] = []

    def now(self):
        return T0 + timedelta(seconds=self.t)

    def sleep(self, seconds):
        self.t += seconds

    def put(self, doc_id, body):
        self.put_at = self.t
        self.token = next(w for w in body.split() if w.startswith("FRESHNESS-"))
        return 7

    def searcher(self, name):
        def search(token):
            self.searched.append(token)
            return token == self.token and self.t - self.put_at >= self.delays[name]
        return search


def run(world, timeout_s=30.0):
    return measure_once(
        put=world.put, searchers={n: world.searcher(n) for n in world.delays},
        now=world.now, sleep=world.sleep, timeout_s=timeout_s, poll_s=0.5,
    )


def test_each_index_gets_its_own_latency_measured_from_the_commit():
    world = FakeWorld({"qdrant": 2.0, "pgvector": 3.5})

    result = {m.index_name: m for m in run(world)}

    assert result["qdrant"].seconds == 2.0
    assert result["pgvector"].seconds == 3.5
    assert {m.doc_version for m in result.values()} == {7}
    assert result["qdrant"].ts_commit == T0


def test_the_probe_searches_for_the_unique_token_it_just_wrote():
    world = FakeWorld({"qdrant": 1.0})

    run(world)

    assert set(world.searched) == {world.token} and world.token.startswith("FRESHNESS-")


def test_an_index_that_never_catches_up_is_missing_from_the_result_after_the_timeout():
    world = FakeWorld({"qdrant": 1.0, "pgvector": 999.0})

    result = run(world, timeout_s=10.0)

    assert [m.index_name for m in result] == ["qdrant"]
    assert world.t <= 10.5


def test_two_probes_use_different_tokens():
    world = FakeWorld({"qdrant": 0.0})

    run(world)
    first = world.token
    run(world)

    assert world.token != first


def test_percentile_uses_nearest_rank():
    values = [float(i) for i in range(1, 21)]

    assert percentile(values, 50) == 10.0
    assert percentile(values, 95) == 19.0
    assert percentile([4.2], 95) == 4.2
