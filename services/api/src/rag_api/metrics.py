"""What the API measures about answers (dashboard K2): numbers and fixed labels, never any text."""
from ragcore.adapters.prometheus import Registry
from ragcore.domain.contracts import SSEEvent, StreamEvent

LATENCY_BUCKETS = (0.1, 0.25, 0.5, 1, 2, 4, 8, 15, 30, 60)


class ApiMetrics:
    def __init__(self, registry: Registry):
        self.registry = registry
        self.answers = registry.counter("rag_answers_total", "Answers by outcome and abstention reason.",
                                        ["outcome", "reason"])
        self.retractions = registry.counter("rag_retractions_total", "Streamed answers retracted, by reason.",
                                            ["reason"])
        self.errors = registry.counter("rag_errors_total", "Streams that ended in an error, by code.",
                                       ["code"])
        self.rewrites = registry.counter("rag_rewrites_total", "Questions rewritten by the agent.")
        self.tokens = registry.counter("rag_tokens_total", "Model tokens, by direction.", ["direction"])
        self.ttft = registry.histogram("rag_ttft_seconds", "Question received to first answer token.",
                                       buckets=LATENCY_BUCKETS)
        self.total = registry.histogram("rag_answer_seconds", "Question received to answer complete.",
                                        buckets=LATENCY_BUCKETS)
        self.retrieve = registry.histogram("rag_retrieve_seconds", "Embedding plus search.",
                                           buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5))
        self.in_flight = registry.gauge("rag_requests_in_flight", "Questions being answered right now.")
        self._open = 0

    def started(self) -> None:
        self._open += 1
        self.in_flight.set(self._open)

    def finished(self) -> None:
        self._open -= 1
        self.in_flight.set(self._open)

    def observe(self, event: StreamEvent) -> None:
        data = event.data
        if event.name == SSEEvent.RETRACT:
            self.retractions.inc(reason=str(data.get("reason") or "unknown"))
        elif event.name == SSEEvent.ERROR:
            self.errors.inc(code=str(data.get("code") or "unknown"))
        elif event.name == SSEEvent.DONE:
            outcome = "abstained" if data.get("abstained") else "answered"
            self.answers.inc(outcome=outcome, reason=str(data.get("reason") or "none"))
            self.rewrites.inc(data.get("rewrites") or 0)
            self.tokens.inc(data.get("tokens_in") or 0, direction="in")
            self.tokens.inc(data.get("tokens_out") or 0, direction="out")
            generated = bool(data.get("tokens_out"))  # an abstention before the model has no first token
            for histogram, key, applies in ((self.ttft, "ttft_ms", generated), (self.total, "total_ms", True),
                                            (self.retrieve, "retrieve_ms", True)):
                if applies and data.get(key) is not None:
                    histogram.observe(data[key] / 1000)
