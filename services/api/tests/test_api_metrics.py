"""Seam 9 (M6): what the API measures about answers (K2 dashboard): TTFT, latency, abstention, retracts."""
from fastapi.testclient import TestClient

from rag_api.app import create_app
from ragcore.adapters.prometheus import Registry
from ragcore.domain.contracts import AskRequest, SSEEvent, StreamEvent


def script(*events):
    async def answer(request: AskRequest):
        for event in events:
            yield event

    return answer


def done(**data):
    base = {"abstained": False, "reason": None, "ttft_ms": 400.0, "total_ms": 1500.0, "retrieve_ms": 80.0,
            "tokens_in": 100, "tokens_out": 20, "rewrites": 0}
    return StreamEvent(SSEEvent.DONE, {**base, **data})


def ask_and_scrape(*events):
    client = TestClient(create_app(script(*events), registry=Registry()))
    client.post("/ask", json={"question": "¿límite diario?"})
    return client.get("/metrics")


def value(response, series):
    for line in response.text.splitlines():
        if line.startswith(series + " "):
            return float(line.rsplit(" ", 1)[1])
    raise AssertionError(f"{series} not found in:\n{response.text}")


def test_metrics_are_served_in_the_prometheus_text_format():
    response = ask_and_scrape(done())

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "# TYPE rag_answers_total counter" in response.text


def test_an_answered_question_counts_and_feeds_the_latency_histograms_in_seconds():
    response = ask_and_scrape(done())

    assert value(response, 'rag_answers_total{outcome="answered",reason="none"}') == 1
    assert value(response, "rag_ttft_seconds_count") == 1
    assert value(response, "rag_ttft_seconds_sum") == 0.4
    assert value(response, "rag_answer_seconds_sum") == 1.5
    assert value(response, "rag_retrieve_seconds_sum") == 0.08
    assert value(response, 'rag_tokens_total{direction="in"}') == 100
    assert value(response, 'rag_tokens_total{direction="out"}') == 20


def test_an_abstention_is_counted_with_its_reason():
    response = ask_and_scrape(done(abstained=True, reason="no_relevant_sources", ttft_ms=None))

    assert value(response, 'rag_answers_total{outcome="abstained",reason="no_relevant_sources"}') == 1
    assert value(response, "rag_ttft_seconds_count") == 0  # no first token to time


def test_a_retraction_is_counted_by_reason():
    response = ask_and_scrape(
        StreamEvent(SSEEvent.RETRACT, {"text": "no sé", "reason": "ungrounded"}),
        done(abstained=True, reason="ungrounded"),
    )

    assert value(response, 'rag_retractions_total{reason="ungrounded"}') == 1


def test_rewrites_and_errors_are_counted():
    response = ask_and_scrape(done(rewrites=1))
    assert value(response, "rag_rewrites_total") == 1

    response = ask_and_scrape(StreamEvent(SSEEvent.ERROR, {"code": "gateway_unreachable"}))
    assert value(response, 'rag_errors_total{code="gateway_unreachable"}') == 1


def test_no_text_of_the_question_or_the_answer_reaches_the_metrics():
    client = TestClient(create_app(script(StreamEvent(SSEEvent.TOKEN, {"text": "secreto"}), done()),
                                   registry=Registry()))
    client.post("/ask", json={"question": "pregunta confidencial"})

    text = client.get("/metrics").text
    assert "secreto" not in text and "confidencial" not in text
