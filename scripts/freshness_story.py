"""The freshness story, for a screen recording (step 6 of the MVP plan): an edit shows up in the answer.

    uv run python scripts/freshness_story.py        (the stack, the query API and a gateway must be running)

1. asks a question and prints the answer with its citations;
2. edits the three articles that state the figure, through the Admin API, exactly like a CMS would;
3. waits until the new figure is searchable in the index and prints how long that took;
4. asks the same question again: the answer now carries the new figure;
5. puts the original articles back, so the knowledge base is as it was.

Everything the script prints is a number or the answer a user would see; nothing secret is read.
"""
import argparse
import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

QUESTION = "What is the daily transfer limit?"
# every English article that states the figure: an article left with the old value would contradict the edit
DOCS = ("transfers-daily_limit-faq-en", "transfers-daily_limit-policy-en", "transfers-overview-en")
OLD, NEW = "5,000", "7,500"  # the daily transfer limit before and after the edit
BOLD, DIM, GREEN, RESET = "\033[1m", "\033[2m", "\033[32m", "\033[0m"


@dataclass
class Reply:
    text: str = ""
    cited: list[str] = field(default_factory=list)
    data_as_of: str | None = None
    ttft_ms: float | None = None
    abstained: bool = False


def ask_sse(client: httpx.Client, question: str, on_token: Callable[[str], None]) -> Reply:
    reply = Reply()
    with client.stream("POST", "/ask", json={"question": question, "locale": "en"}, timeout=120) as response:
        response.raise_for_status()
        name = None
        for line in response.iter_lines():
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:") and name:
                data = json.loads(line[5:].strip())
                if name == "token":
                    reply.text += data["text"]
                    on_token(data["text"])
                elif name == "retract":
                    reply.text, reply.abstained = data["text"], True
                elif name == "citations":
                    reply.cited = [c["title"] for c in data["citations"]]
                elif name == "error":  # a failed answer must show, not look like an empty one
                    reply.text, reply.abstained = f"[error: {data.get('code', 'unknown')}]", True
                    on_token(reply.text)
                elif name == "done":
                    reply.data_as_of, reply.ttft_ms = data.get("data_as_of"), data.get("ttft_ms")
                    reply.abstained = reply.abstained or data.get("abstained", False)
                name = None
    return reply


def tell_story(
    *, ask: Callable[[str], Reply], put: Callable[[str, str], None], searchable: Callable[[str, str], bool],
    originals: dict[str, str], say: Callable[[str], None], clock: Callable[[], float],
    sleep: Callable[[float], None], timeout_s: float = 60.0, poll_s: float = 0.1,
) -> dict:
    """The whole sequence with every side effect injected; returns the numbers it measured."""
    edited = {doc: body.replace(OLD, NEW) for doc, body in originals.items()}
    try:
        say(f"{DIM}reset: the articles state USD {OLD}{RESET}")
        for doc, body in originals.items():
            put(doc, body)
        wait(searchable, originals, OLD, clock, sleep, timeout_s, poll_s)

        say(f"\n{BOLD}1. The question{RESET}")
        before = ask(QUESTION)
        say_reply(say, before)

        say(f"\n{BOLD}2. Someone edits the policy: USD {OLD} -> USD {NEW}{RESET}")
        for doc, body in edited.items():
            put(doc, body)
        started = clock()
        seconds = wait(searchable, edited, NEW, clock, sleep, timeout_s, poll_s, started)
        say(f"{GREEN}edit committed -> searchable in {seconds:.1f} s{RESET}")

        say(f"\n{BOLD}3. The same question{RESET}")
        after = ask(QUESTION)
        say_reply(say, after)
    finally:
        for doc, body in originals.items():  # the knowledge base is left as it was found
            put(doc, body)
    return {
        "seconds_to_searchable": round(seconds, 2),
        "before_states_old": OLD in before.text, "before_states_new": NEW in before.text,
        "after_states_new": NEW in after.text, "after_states_old": OLD in after.text,
        "ttft_ms_before": before.ttft_ms, "ttft_ms_after": after.ttft_ms,
    }


def wait(searchable, docs, figure, clock, sleep, timeout_s, poll_s, started=None) -> float:
    started = clock() if started is None else started
    pending = set(docs)
    while pending:
        pending = {doc for doc in pending if not searchable(doc, figure)}
        if clock() - started > timeout_s:
            raise TimeoutError(f"not searchable after {timeout_s:.0f} s: {sorted(pending)}")
        if pending:
            sleep(poll_s)
    return clock() - started


def qdrant_searchable(client, collection: str = "kb_live") -> Callable[[str, str], bool]:
    """``searchable(doc_id, figure)``: some chunk of the document in the live index states the figure."""
    from qdrant_client import models

    def searchable(doc: str, figure: str) -> bool:
        points, _ = client.scroll(
            collection, limit=10, with_payload=True,
            scroll_filter=models.Filter(must=[models.FieldCondition(key="doc_id",
                                                                    match=models.MatchValue(value=doc))]))
        return any(figure in p.payload["text"] for p in points)  # a chunk is replaced in place: one is enough

    return searchable


def say_reply(say: Callable[[str], None], reply: Reply) -> None:
    cited = ", ".join(reply.cited) or "no citations"
    as_of = f"  data as of {reply.data_as_of[:19]}" if reply.data_as_of else ""
    say(f"{DIM}sources: {cited}{as_of}{RESET}")


def main() -> int:
    parser = argparse.ArgumentParser(description="the freshness story, for a screen recording")
    parser.add_argument("--admin", default="http://localhost:8000")
    parser.add_argument("--api", default="http://localhost:8001")
    parser.add_argument("--qdrant", default="http://localhost:6333")
    args = parser.parse_args()

    from qdrant_client import QdrantClient

    from kbgen.generator import generate_articles
    from kbgen.sheet import load_sheet

    articles = {a.doc_id: a for a in generate_articles(load_sheet("kb/product_sheet.yaml"))}
    originals = {doc: articles[doc].body_md for doc in DOCS}
    searchable = qdrant_searchable(QdrantClient(url=args.qdrant))

    def put(doc: str, body: str) -> None:
        a = articles[doc]
        httpx.put(f"{args.admin}/articles/{doc}", timeout=30,
                  json={"title": a.title, "body_md": body, "locale": a.locale, "product": a.product}
                  ).raise_for_status()

    def say(text: str) -> None:
        print(text, flush=True)

    with httpx.Client(base_url=args.api) as client:
        def ask(question: str) -> Reply:
            print(f"> {question}\n  ", end="", flush=True)
            reply = ask_sse(client, question, lambda piece: print(piece, end="", flush=True))
            print()
            return reply

        numbers = tell_story(ask=ask, put=put, searchable=searchable, originals=originals, say=say,
                             clock=time.monotonic, sleep=time.sleep)
    print(json.dumps(numbers, indent=2))
    return 0 if numbers["after_states_new"] and not numbers["after_states_old"] else 1


if __name__ == "__main__":
    sys.exit(main())
