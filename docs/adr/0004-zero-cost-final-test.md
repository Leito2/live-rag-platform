# ADR-0004: The final cloud test costs US$0

- **Status:** accepted; the GCP part is superseded by ADR-0006 (AWS Free Plan)
- **Date:** 2026-11-06

## Context
The plan budgeted < US$3 for the final test (M8): ~US$2 of Claude Haiku plus cents of GCP. The owner's
constraint is stricter: the project must not generate any charge. A GCP budget alert only *notifies*; it
does not stop spending.

## Decision
- **GCP:** create the account just before M7 and run M7–M8 inside the **free trial**. In the free trial
  GCP does not charge unless the owner upgrades the account manually. The budget alert stays as an extra signal.
- **LLM:** the final test uses a provider with a **free tier** (Gemini via Google AI Studio, or Groq) through
  `llm-gateway`. No Haiku. The provider swap is configuration only (ADR-6).
- **Artifact Registry:** images under 250 MB each, deleted by `terraform destroy` (the free tier is 0.5 GB).
- **Vertex AI Pipelines:** dropped (no free tier). `rag-quality-loop` runs only with `kfp.local`.
- **D3:** one retry of M8 is allowed, with `destroy` between attempts.

## Considered options
- **Paid account + budget alert + kill switch** (Pub/Sub → function that disables billing): works after the
  trial ends, but it is more setup and a mistake can still cost money before the switch fires.
- **Haiku for a ~20-question subset** (cents): a quality comparison against a frontier-lab model. Kept as an
  optional add-on only.

## Consequences
- Free-tier rate limits apply: the eval runs with low concurrency.
- The CV and README name the free provider instead of Claude Haiku; the cost headline becomes US$0.
- Free trial and free tier terms must be checked again right before M7 (risk R5).
