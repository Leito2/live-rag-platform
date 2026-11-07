"""Seam 5 (M4): the HTTP surface: POST /ask streams SSE, GET / serves the UI, bad input is rejected."""
import json
import socket
import threading
import time

import httpx
import uvicorn
from fastapi.testclient import TestClient

from rag_api.app import create_app
from ragcore.domain.contracts import AskRequest, SSEEvent, StreamEvent


def parse(lines):
    """SSE lines -> [(event, data)], skipping comments."""
    events, name = [], None
    for line in lines:
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            events.append((name, json.loads(line[5:])))
    return events


async def scripted(request: AskRequest):
    yield StreamEvent(SSEEvent.STATUS, {"state": "generating"})
    yield StreamEvent(SSEEvent.TOKEN, {"text": request.question})
    yield StreamEvent(SSEEvent.DONE, {"abstained": False})


def test_ask_streams_the_events_with_the_headers_proxies_need():
    client = TestClient(create_app(scripted))

    with client.stream("POST", "/ask", json={"question": "¿límite diario?"}) as response:
        lines = list(response.iter_lines())

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    assert parse(lines) == [
        ("status", {"state": "generating"}),
        ("token", {"text": "¿límite diario?"}),
        ("done", {"abstained": False}),
    ]


def test_an_invalid_question_is_rejected_before_streaming():
    client = TestClient(create_app(scripted))

    assert client.post("/ask", json={"question": "x"}).status_code == 422
    assert client.post("/ask", json={}).status_code == 422
    assert client.post("/ask", json={"question": "ok question", "locale": "fr"}).status_code == 422


def test_the_ui_and_the_health_check_are_served():
    client = TestClient(create_app(scripted))

    page = client.get("/")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    assert "/ask" in page.text
    assert client.get("/healthz").json() == {"status": "ok"}


def test_a_crash_inside_the_stream_reaches_the_client_as_an_error_event_without_details():
    async def broken(request):
        yield StreamEvent(SSEEvent.TOKEN, {"text": "partial"})
        raise RuntimeError("secret internal detail")

    client = TestClient(create_app(broken))

    with client.stream("POST", "/ask", json={"question": "hello there"}) as response:
        events = parse(response.iter_lines())

    assert events[-1] == ("error", {"code": "internal_error"})
    assert "secret" not in json.dumps(events)


def serve(app):
    """Run the app on a real socket so a client can really disconnect."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    return server, thread, port


def test_a_client_that_disconnects_stops_the_generation():
    """M4 acceptance: cancelling stops the generation (the model call would be closed in `finally`)."""
    stopped = threading.Event()

    async def endless(request):
        try:
            while True:
                yield StreamEvent(SSEEvent.TOKEN, {"text": "tok "})
                await __import__("asyncio").sleep(0.02)
        finally:
            stopped.set()

    server, thread, port = serve(create_app(endless))
    try:
        with httpx.Client(timeout=10) as client, client.stream(
            "POST", f"http://127.0.0.1:{port}/ask", json={"question": "never ends"}
        ) as response:
            first = next(line for line in response.iter_lines() if line.startswith("data:"))
            assert "tok" in first
        # leaving the `with` closes the connection: the server must notice and cancel the generator
        assert stopped.wait(5), "the generator kept running after the client left"
    finally:
        server.should_exit = True
        thread.join(5)
