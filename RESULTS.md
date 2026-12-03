# Project Results — Live RAG Platform

A one-page report of what was built, what ran where, and what was measured. Every number here comes from a
command in this repository; the long explanations live in the [README](README.md), the design in
[`PLAN.md`](PLAN.md) and the decisions in [`docs/adr/`](docs/adr/).

**In one sentence:** a question-answering system over a knowledge base that keeps changing, where an edit is
searchable about 2 seconds after it is saved, every answer cites its sources or the system says it does not
know, and the whole project, cloud run included, cost **$0**.

## Results at a glance

| What | Result |
|---|---|
| **Cloud run on AWS** (EC2, 30 questions over the internet) | answerable correct **1.00**, false abstention **0.00**, abstention precision / recall **1.00 / 1.00**, 0 errors, first token p50 **1.0 s** / p95 **1.7 s** |
| Same agent, local stack, 3 independent samples of 30 | answerable correct 1.00 in all three, figure hallucination 0.00, citation precision 1.00 |
| Edit saved → searchable (20 probes) | p50 **1.8 s**, p95 **~2.1 s**, in both Qdrant and pgvector |
| Edit → next answer carries the new value (live demo, one run) | searchable in **2.6 s**, answer changed from USD 5,000 to USD 7,500 ([GIF](docs/img/freshness-story.gif)) |
| Hybrid retrieval, Recall@5 (476 questions) | **0.92** Qdrant / **0.94** pgvector, against 0.84 for vectors alone |
| LLM judge agreement with labels | Cohen's kappa **0.79** (bar fixed in advance: 0.6) |
| Faithfulness of the answers shown | 24 of 24 supported by their cited sources, according to the validated judge |
| Platform overhead before the model | first token p50 33 ms, p95 71 ms (mock model) |
| Tests | **286** unit tests in CI (no Docker, no network) + **36** integration tests against real services |
| Total cost | **$0** (free tiers and AWS Free Plan credits) |

## What the system does

A fictional bank keeps 340 help articles (Spanish and English) about fees, limits and deadlines. Editors change
them all the time. Most RAG demos index a static folder once; this one is built for the case where the answer
was right yesterday and is wrong today.

```mermaid
flowchart LR
  subgraph Ingest["Ingest path: an edit becomes searchable"]
    A[Admin API<br/>PUT /articles] -->|one transaction| B[(Postgres<br/>articles + outbox)]
    B --> C[Outbox relay]
    C -->|kb-changes, key doc_id| D[[Redpanda / Kafka]]
    D --> E[Spark Structured Streaming<br/>2 s micro-batches]
    E -->|same vectors, same IDs| F[(Qdrant)]
    E --> G[(pgvector)]
    E -->|drop cached answers of edited docs| H
  end
  subgraph Query["Query path: a question becomes a cited answer"]
    U[User] -->|POST /ask| API[FastAPI, SSE stream]
    API --> AG[LangGraph agent<br/>retrieve, grade, rewrite,<br/>generate, check]
    AG --> F
    AG --> H[llm-gateway<br/>cache, breaker, budget]
    H --> M[Free-tier LLM<br/>Groq gpt-oss-20b]
  end
```

- **Ingest:** saving an article writes the article and an event in the same Postgres transaction (transactional
  outbox), so no change is ever lost. A relay publishes the event to Kafka; Spark chunks, embeds and writes the
  same vectors to both Qdrant and pgvector with deterministic IDs, so replays never duplicate. Late or repeated
  events are ignored by version, and a shorter article leaves no orphaned chunks behind.
- **Query:** a LangGraph agent retrieves (vectors + keywords, fused with RRF), grades what it found, rewrites the
  question once if nothing helped, writes an answer that cites `[n]`, and checks every figure against the
  sources. If it cannot cite, it abstains. Tokens stream to the browser as they are written; if the final check
  fails, the text already shown is retracted.
- **Every model call** goes through a separate gateway project with an answer cache, a circuit breaker and a
  budget cap. The cache entry of an edited article is dropped as soon as the edit is indexed.

## The cloud run on AWS

The final test ran on the **AWS Free Plan** ([ADR-0006](docs/adr/0006-aws-free-plan-for-the-final-test.md)),
provisioned with Terraform ([`infra/aws/`](infra/aws/)); `terraform destroy` removes all of it.

**What Terraform created (8 resources):**

| Resource | Why |
|---|---|
| EC2 `t3.small` (2 GB, Amazon Linux 2023, 20 GB gp3) | runs one container: the query API and the LLM gateway |
| Security group | port 80 open **only to the owner's IP** (`/32`); the API has no login and every question spends free quota |
| IAM role, inline policy, instance profile | the instance can read **only** its bundle and the `/rag-final-test/*` secrets, nothing else |
| Private S3 bucket + public-access block + object | the 0.5 MB code bundle the instance builds its image from |

**What it did not create, on purpose:** no NAT gateway, load balancer, managed database, Kubernetes or Fargate,
the services that turn credits into a bill. A test (`tests/test_infra.py`) fails if any of them appears.

**Security choices:**
- The three secrets (Qdrant URL and key, Groq key) live in **SSM Parameter Store** as `SecureString`, created by
  hand with the AWS CLI. Terraform never sees them, so the state file holds no key.
- **IMDSv2 only** on the instance; least-privilege role scoped to one object and one parameter prefix.
- The bootstrap script reads the keys at boot with the instance role; nothing secret is written to disk or
  to the user data.

**Where each piece ran:**

| Piece | Where |
|---|---|
| Query API + gateway | AWS EC2, us-east-1 |
| Vector index (340 articles, 660 chunks) | Qdrant Cloud free cluster |
| Language model | Groq free tier, `openai/gpt-oss-20b`, through the gateway |
| Client (30 questions over HTTP/SSE) | the owner's laptop, over the public internet |

**Result** (30 questions: 12 plain, 6 colloquial with typos, 6 multi-hop, 6 unanswerable; seed 11):

| Metric | AWS |
|---|---|
| Correct, answerable questions | 1.00 (plain 1.00, colloquial 1.00, multi-hop 1.00) |
| Correct, unanswerable (abstained) | 1.00 |
| Abstention precision / recall / F1 | 1.00 / 1.00 / 1.00 |
| False abstention | 0.00 |
| Cites / citation precision | 1.00 / 1.00 |
| Figure hallucination | 0.00 |
| Retracted | 0.20 (exactly the 6 unanswerable questions; 0.00 among the answerable) |
| Errors | 0.00 |
| First token p50 / p95 | 0.99 s / 1.70 s |
| Total answer time p50 / p95 | 1.05 s / 1.70 s |
| Rewrites per question | 0.07 |

What it does not show: a true cold start. The instance had finished building its image before the questions
began, so the first request (1.0 s) is a warm one. The stop/start measurement planned in ADR-0006 was not run.

## Every final-test run, side by side

| Run | Host | Correct, answerable | False abstention | First token p95 |
|---|---|---|---|---|
| Local, before the citation fixes | laptop | 0.62 | 0.38 | 1.56 s |
| Local, after the fixes (seeds 11, 12, 13) | laptop | 1.00 / 1.00 / 1.00 | 0.00 | 1.44–1.90 s |
| Public tunnel + Qdrant Cloud (before the fixes) | laptop behind Cloudflare | 0.67 | 0.33 | 2.60 s |
| **AWS EC2 + Qdrant Cloud (after the fixes)** | **cloud** | **1.00** | **0.00** | **1.70 s** |

The jump from 0.62 to 1.00 is the most instructive part of the project. The agent looked too strict: a third of
the good questions ended in "I don't know". Counting the abstentions **by reason** showed all of them were
`uncited`, and recording **how** each answer wrote its citations showed the model used the full-width `【1】`
instead of `[1]`. The model was right; the parser was not reading it. Three format fixes in one shared parser
(full-width, grouped `[4, 5]`, and `5 000` with a space as thousands separator) closed the gap without touching
the prompt. Details in the README, "Final test, local rehearsal".

## All the measurements

| Area | Measurement | Value |
|---|---|---|
| Freshness | edit committed → retrievable, 20 probes | p50 1.8 s, p95 ~2.1 s (first probe after a cold start: 48 s) |
| Retrieval | Recall@5, hybrid, Qdrant / pgvector | 0.922 / 0.944 |
| Retrieval | Recall@5, dense only (both stores) | 0.839 |
| Retrieval | Hit@5 / MRR, hybrid Qdrant | 1.000 / 0.979 |
| Retrieval | search latency p95, hybrid, Qdrant / pgvector | 28.6 ms / 18.6 ms |
| Streaming | first token, mock model, server p50 / p95 | 33 ms / 71 ms |
| Agent vs plain RAG | unanswerable questions abstained (local `qwen3:1.7b`, 60 questions) | agent ~42 %, plain RAG 0 % |
| Final test | answerable correct, 3 local samples + AWS | 1.00 in all four |
| Judge | Cohen's kappa, `gpt-oss-120b` vs 55 labels | 0.79 (`gemma3:4b`: 0.34, rejected) |
| Judge | answers shown that the judge found supported | 24 / 24 |
| Cost | answer cache hit rate (mock, repeated questions) | 47.6 % |
| Cost | money spent, whole project | $0 |

## What is observed and traced

Nothing below records the text of a question or an answer: metrics are numbers and labels only.

- **Prometheus metrics** exported by the services, among them: `rag_ttft_seconds`, `rag_answer_seconds`,
  `rag_retrieve_seconds`, `rag_answers_total` (by outcome), `rag_retractions_total`, `rag_rewrites_total`,
  `rag_tokens_total`, `rag_errors_total`, `rag_requests_in_flight`; ingestion `rag_ingest_lag_seconds`,
  `rag_ingest_batch_seconds`, `rag_ingest_batches_total`, `rag_ingest_batch_failures_total`,
  `rag_ingest_events_total`, `rag_ingest_chunks_total`; freshness `rag_freshness_seconds`,
  `rag_freshness_probes_total`, `rag_freshness_timeouts_total`; and the gateway's budget and cache metrics.
- **Three Grafana dashboards, provisioned from code:** K1 freshness and ingestion, K2 answers (first token,
  abstention and retraction rate, retrieval latency), K3 cost and cache (tokens, hit rate, budget left, breaker
  state). Captures in [`docs/img/`](docs/img/).
- **Five alert rules** ([`observability/alerts.yml`](observability/alerts.yml)): freshness p95, growing ingest
  lag, failing batches, retraction rate, gateway budget above 80 %. A test fails if a dashboard or an alert uses
  a metric nobody exports.
- **Postgres tables for analysis:** `freshness_events` (commit, indexed and retrievable timestamps per document
  and per index) and `qa_log` (abstained, retracted, citations, cost, feedback).
- **BigQuery export** (`services/analytics_exporter`): Postgres → Parquet → BigQuery, with three SQL reports
  (daily freshness, daily cost, abstention gaps that point at missing articles). The SQL is tested in CI on
  DuckDB through `sqlglot`, so no cloud account is needed to check it.
- **Every evaluation run** writes numbers only to a JSONL log (and to MLflow when installed): per-question
  diagnosis with the abstention reason, the citation format, the figures shown and whether they appear in the
  sources.

## Technologies

| Layer | Technology | Why this one |
|---|---|---|
| Source of truth | PostgreSQL 17 + transactional outbox | a change and its event commit together, so none is lost |
| Event log | Redpanda (Kafka API) | Kafka semantics in one small container that fits 8 GB |
| Stream processing | Spark Structured Streaming 3.5, `foreachBatch` | micro-batches embed many edits at once; replays converge |
| Embeddings | `multilingual-e5-small`, ONNX int8 on CPU | Spanish + English, 384 dimensions, no GPU |
| Vector stores | Qdrant and pgvector, fed with identical vectors | measured against each other on the same data |
| Retrieval | dense + keyword fused with RRF | each side covers the other's failures (typos vs exact figures) |
| Agent | LangGraph | explicit graph: grade, rewrite, generate, check, abstain |
| API | FastAPI + Server-Sent Events | streaming over plain HTTP, real cancellation when the client leaves |
| LLM access | own `llm-gateway` (OpenAI-compatible) | cache, circuit breaker, budget cap; swapping models is configuration |
| Models | Groq free tier (`gpt-oss-20b` answers, `gpt-oss-120b` judge); Ollama locally | $0 |
| Observability | Prometheus, Grafana (dashboards as code), alert rules | |
| Analytics | BigQuery, SQL tested on DuckDB with `sqlglot` | |
| Infrastructure | Docker Compose with memory limits; Terraform for AWS (and GCP, validate only) | |
| Quality | `uv` workspace, `ruff`, `pytest`, GitHub Actions CI, retrieval and agent gates against a baseline | |
| Architecture | hexagonal-lite ([ADR-0002](docs/adr/0002-hexagonal-lite.md)), enforced by a test on the imports | |

## Engineering practices worth noticing

- **Measure first, then fix.** Two real bugs were found only by measuring: a keyword query that required every
  word (Recall 0.51 → 0.96 after the fix) and a connection per search that made pgvector look 10× slower.
- **Numbers that can be wrong are reported as wrong.** Earlier README numbers that the citation bug had made
  worse are kept and corrected in place, with the cause.
- **A judge is not trusted until it is validated.** The first judge failed the agreement bar and was replaced;
  the labels were written by LLMs and a human pass is listed as open.
- **CI needs no services.** Domain rules, the agent with a deterministic stand-in model, the BigQuery SQL and the
  Terraform layout are all tested without Docker, cloud or network.
- **Decisions are written down** as ADRs, including the ones that changed (GCP → tunnel → AWS).

## Limits, stated plainly

- 90 local questions plus 30 on AWS, from one synthetic knowledge base and one free-tier model. 1.00 means "no
  failure in these samples", not "never fails"; one error moves a rate by 3 points.
- Two of the three local samples were used while finding the bugs; the third and the AWS run were not.
- No true cold start was measured on AWS.
- The judge's labels come from LLMs; no person has labelled them yet.
- The synthetic questions reuse the articles' wording, which favours keyword search; real traffic would differ.

## Reproduce

```bash
uv sync --all-packages --dev && uv run pytest -q     # 286 unit tests, no services
make up PROFILE=full-lite && make kb-seed             # the whole stack on 8 GB
make freshness-demo                                   # edit -> searchable, p50/p95
make final-test-local                                 # 30 questions with a free-tier model
```

The AWS run, step by step, is in [`docs/FINAL_TEST.md`](docs/FINAL_TEST.md) (secrets with
`scripts/aws_put_secrets.py`, `terraform apply`, `scripts/final_test_remote.py`, `terraform destroy`).
