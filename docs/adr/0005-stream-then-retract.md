# ADR-0005: Stream first, retract on failed groundedness (decision D2)

- **Status:** accepted
- **Date:** 2026-11-06

## Context
The groundedness check can only run on the complete answer. Streaming tokens over SSE shows text before the
check. In a fintech help center the user may read a wrong fee before it is replaced. Verifying first avoids
that, but TTFT grows to the full generation time (~2–3 s).

## Decision
Stream by default. When the NLI check (ONNX, ~100 ms per answer) fails, send `event: retract` and the client
replaces the text with the abstention. Measure the retract rate in every evaluation run: if it goes above ~2%,
switch the default to verify-first (the client shows `status: checking` while it waits).

## Considered options
- **Verify first:** never shows unsupported text; TTFT ≈ full generation time.
- **Verify per sentence and emit only verified sentences:** a middle ground, but more complex. Revisit only
  if the retract rate is high and verify-first TTFT is too slow.

## Consequences
- Both modes stay implemented and configurable, so the trade-off is reported with data.
- The UI must handle `retract` cleanly (replace the text, show why).
