# 📡 Live RAG Platform

> RAG over a knowledge base that changes: Postgres outbox/CDC → Kafka → Spark Structured Streaming → Qdrant + pgvector,
> an agentic LangGraph retriever that cites or abstains, token streaming over SSE, and a final test on AWS with
> a free-tier LLM. **Headline:** _an edit is searchable in p95 2.1 s; on AWS the agent answered every answerable
> question and abstained on every unanswerable one (30 of 30), first token p95 1.7 s with a free-tier model; total
> cost $0._
>
> 📊 **[Project results: what ran where, every metric, what is traced → `RESULTS.md`](RESULTS.md)**

**Status:** 🟢 M0–M6b built and measured locally; M7's GCP Terraform written and validated, never applied (GCP rejected the
card); **M8 run on AWS** (EC2 on the Free Plan, Terraform in `infra/aws`; `terraform destroy` removes everything), after a local rehearsal
and a run through a public tunnel. Full design in [`PLAN.md`](PLAN.md) (Spanish). Courses behind it: Stream engines
(Spark for ML ingestion), LLM Token Streaming, Grafana & latency engineering (Learning vault).

## TL;DR — Results at a Glance

Numbers are local (8 GB laptop, CPU) unless the row says AWS; they come from the sections below and from [`RESULTS.md`](RESULTS.md).

| What | Result | Where |
|---|---|---|
| Edit → retrievable (20 probes) | p50 1.8 s, p95 ~2.1 s, both Qdrant and pgvector | Measuring freshness |
| Hybrid retrieval, Recall@5 | 0.92 (Qdrant) / 0.94 (pgvector) vs 0.84 dense only | Qdrant vs pgvector |
| Platform overhead before the model (mock) | TTFT p50 33 ms, p95 71 ms | Streaming with SSE |
| Unanswerable questions, plain pipeline vs agent | never abstains vs abstains on ~42 % (qwen3:1.7b, 60 questions) | Evaluation harness |
| **AWS EC2 + Qdrant Cloud + free-tier model (30 questions over the internet)** | answerable correct 1.00, false abstention 0.00, abstention precision and recall 1.00, 0 errors, TTFT p50 1.0 s / p95 1.7 s | [`RESULTS.md`](RESULTS.md) |
| Free-tier model through the gateway (3 samples of 30) | answerable correct 1.00 / 1.00 / 1.00, false abstention 0.00, abstention precision and recall 1.00, TTFT p95 1.4-1.9 s; the first run had 0.62 until three citation-format bugs of ours were fixed | Final test |
| LLM judge vs 55 labels | kappa 0.79 with `gpt-oss-120b` as judge (0.34 with `gemma3:4b`), above the 0.6 bar; labels by LLMs, no human pass yet | Judge validation |
| Answer cache (mock, repeated questions) | 47.6 % hits; the cached answer is dropped once the edit is indexed (integration test) | Cost engineering |
| Cloud cost | $0: AWS Free Plan credits for one `t3.small` (no NAT, load balancer or managed database) | `docs/FINAL_TEST.md` |

## Part I — The Big Picture

### 1. The problem: stale RAG in a regulated domain

A RAG assistant answers from the documents it indexed. Most systems index once, or every night. If the fee for an
international transfer changes at 10:00 and the index is rebuilt at midnight, at 10:30 the assistant still quotes the
old fee: in a bank, that is wrong financial information. On top of that come the usual problems of RAG in
production: inventing figures, never saying "I don't know", a blank screen while the model writes, and the cost of
every question.

This project builds the help-center assistant of a fictional bank (340 articles in Spanish and English about fees,
limits and deadlines) where **an edit reaches the index in about two seconds** and **every answer cites its sources
or says it does not know**. The knowledge base is generated from one product sheet, so the right answer to every
test question is known and every claim in this README is measured.

### 2. How it works, in plain words

```mermaid
flowchart LR
  subgraph Ingest["An edit becomes searchable (~2 s)"]
    A[Admin API] -->|one transaction| B[(Postgres<br/>article + outbox)]
    B --> C[Outbox relay] --> D[[Redpanda / Kafka]]
    D --> E[Spark Structured Streaming<br/>2 s micro-batches]
    E -->|same vectors| F[(Qdrant)]
    E --> G[(pgvector)]
  end
  subgraph Query["A question becomes a cited answer"]
    U[User] -->|POST /ask| API[FastAPI, SSE]
    API --> AG[LangGraph agent]
    AG --> F
    AG --> GW[LLM gateway] --> M[Free-tier LLM]
  end
  E -.->|drop cached answers of edited docs| GW
```

1. **An editor saves an article.** The article and a "this changed" note are written in the same database
   transaction, so a change can never be lost (the *transactional outbox* pattern).
2. **A relay publishes the note** to a Kafka topic (Redpanda), in order per article.
3. **Spark reads the changes every 2 seconds**, splits each article into chunks, turns them into vectors and writes
   them to two vector databases. Old, repeated and late events are ignored by version, and an article that got
   shorter leaves no stale chunks behind.
4. **A user asks a question.** An agent searches by meaning *and* by exact words, keeps only the useful chunks,
   tries once more with other words if nothing helps, and writes an answer that cites `[1]`, `[2]`.
5. **The answer streams token by token.** If it cites nothing, or states a figure the sources do not contain, it is
   taken back and replaced with "I don't know".

### 3. Core concepts, in one line each

| Concept | In one line | Where it matters here |
|---|---|---|
| RAG | Search the documents first, then let the model answer only from what was found | the whole query path |
| Embeddings | A text turned into numbers, so texts with the same meaning are close | e5-small, 384 dimensions, CPU |
| Hybrid search + RRF | Search by meaning and by exact words, then merge the two rankings | finds `USD 5.000` and typos alike |
| Transactional outbox / CDC | Save the change and its event together, publish the event afterwards | no edit is ever lost |
| Micro-batch streaming | Process changes in small groups every few seconds | many edits, one embedding call |
| Idempotency | Doing it twice gives the same result as doing it once | replays overwrite instead of duplicating |
| Agentic RAG | The pipeline decides: is this useful, search again, answer or abstain | LangGraph graph |
| Groundedness | Every claim must be in the sources | every figure is checked in code |
| SSE and TTFT | Stream the answer as it is written; time until the first word | first token p95 1.7 s on AWS |
| LLM-as-judge + kappa | A model grades answers, trusted only if it agrees with labels | kappa 0.79, bar 0.6 |

### 4. Tech stack

| Layer | Technology | Why |
|---|---|---|
| Source of truth | PostgreSQL 17 + transactional outbox | an article and its event commit together |
| Event log | Redpanda (Kafka API) | Kafka semantics in one small container |
| Stream processing | Spark Structured Streaming 3.5 (`foreachBatch`) | batches the embeddings; checkpoints and retries |
| Embeddings | `multilingual-e5-small`, ONNX int8 on CPU | Spanish + English, no GPU, same model at ingest and query |
| Vector stores | Qdrant and pgvector, fed with identical vectors | a fair, measured comparison |
| Agent | LangGraph | an explicit graph: grade, rewrite, generate, check, abstain |
| API | FastAPI + Server-Sent Events | streaming over plain HTTP, real cancellation |
| LLM access | my own `llm-gateway` (OpenAI-compatible) | cache, circuit breaker, budget cap in one place |
| Models | Groq free tier (`gpt-oss-20b`, judge `gpt-oss-120b`); Ollama locally | $0 |
| Observability | Prometheus, Grafana (dashboards as code), alert rules | freshness, answers, cost |
| Analytics | BigQuery, SQL tested on DuckDB with `sqlglot` | no cloud needed in CI |
| Infrastructure | Docker Compose (8 GB budget), Terraform, AWS EC2 + S3 + IAM + SSM, Qdrant Cloud | the final cloud test |
| Quality | `uv`, `ruff`, `pytest`, GitHub Actions | 286 unit tests in CI, no services needed |

**Considered and not used:** Debezium (more RAM than 8 GB allows; same event contract, so it can replace the relay),
Flink (millisecond latency is not needed; batching the embeddings is), GCP Cloud Run (card rejected; its Terraform is
kept and validated), Hugging Face Docker Spaces (paid for free accounts), Lambda and Fargate (cost, and SSE
needs an adapter on Lambda), an NLI verifier (no measured gap to close, see "Why the system abstains"), a reranker
(the port exists, no model is wired).

### 5. Design decisions

Each decision with real alternatives is written down as an ADR in [`docs/adr/`](docs/adr/):

| Decision | Choice | Price paid |
|---|---|---|
| Capture changes | Transactional outbox + relay, not Debezium | one extra table and process |
| Avoid duplicates | Deterministic chunk IDs (`uuid5(doc_id#chunk)`) | changing the ID scheme invalidates every index |
| Order and deletes | `doc_version` never goes down; leftovers are deleted | versions are recorded last in every batch |
| Two indexes | Same vectors in Qdrant and pgvector | double writes |
| Model access | Always through the gateway (PLAN.md ADR-6) | one more network hop and service |
| Cached answers | Invalidated after the indexes are written, not before ([ADR-0003](docs/adr/0003-cache-invalidation-after-indexing.md)) | ingestion depends on the gateway |
| Show or verify first | Stream, then retract if the check fails ([ADR-0005](docs/adr/0005-stream-then-retract.md)) | a user may briefly see text that is taken back |
| Code layout | Hexagonal-lite ([ADR-0002](docs/adr/0002-hexagonal-lite.md)), enforced by a test | more files |
| Cloud at $0 | One EC2 instance on the AWS Free Plan ([ADR-0006](docs/adr/0006-aws-free-plan-for-the-final-test.md)) | no scale to zero |

## Part II — Components

### The knowledge base and the outbox (M1)

**Concept.** The knowledge base lives in Postgres, like the content system of a real help center. Every
time an editor saves or deletes an article, the platform must tell the search indexes, and it must
never forget to. The *transactional outbox* pattern makes that safe: the article and a "this changed"
note are written in the **same database transaction**, so either both exist or neither does. A small
relay then reads the notes in order and publishes them to Redpanda.

**How it works here.**
- `kb/product_sheet.yaml` is the structured truth (fees, limits, deadlines of a fictional bank).
  `kbgen` turns it into 340 Spanish/English articles, deterministically, so the answers to the
  evaluation questions are known in advance. Change one value and only the articles that state it change.
- The Admin API (`PUT`/`DELETE /articles/{id}`) stands in for the CMS. `doc_version` goes up on every
  change, including delete and restore, and saving identical content again emits nothing.
- The outbox relay publishes each note to topic `kb-changes` keyed by `doc_id`, then marks it as sent.
  If it is killed between those two steps the note is published again with the same `event_id`:
  delivery is at-least-once, a change is never lost, and consumers drop duplicates by version.

**Technical details.** Version rules are pure functions in `ragcore.domain.articles`; the relay core
(`relay_once`) has no Postgres or Kafka imports and is tested with fakes. Two integration tests run the
real thing (Postgres + Redpanda in Docker, `make test-integration`): one edit gives exactly one event,
and killing the relay mid-flight loses no change.
## Part III — Live Ingestion

**Concept.** Indexing live is not just inserting. A live index has to handle four cases: a new article
(insert its chunks), an edited one (update its chunks **and delete the leftovers** if it got shorter), a
deleted one (delete every chunk) and an old event that arrives late (**ignore it**). Most RAG tutorials
cover only the first. Indexes with orphaned chunks or stale versions are the quiet cause of many outdated
answers.

**How it works here.** Spark Structured Streaming reads topic `kb-changes` in 2-second micro-batches. For
each batch it keeps only the highest `doc_version` per document (five quick saves are embedded once), drops
versions that are not newer than the indexed one, chunks by Markdown headings, embeds in batches with
multilingual-e5-small (ONNX int8, CPU), and writes the **same vectors** to Qdrant and pgvector with
deterministic IDs, so a replayed batch overwrites instead of duplicating. The version is recorded last: if
anything fails, Spark retries the batch and it converges. Events that cannot be parsed go to a dead-letter
topic (`dlq`) and the stream keeps going.

**Technical details.**
- `foreachBatch` is a thin shell. All the rules live in `ragcore.application.indexing` and are unit-tested
  without Spark; one integration test per case runs the real pipeline in Docker.
- Re-indexing is blue/green: `make reindex` builds a new Qdrant collection from the `articles` table with
  the same code, then swaps the `kb_live` alias atomically. A catch-up pass covers edits made while it ran.
- Qdrant fuses dense and sparse (hashed term frequencies, IDF applied by Qdrant) with RRF; pgvector fuses
  its HNSW search with `tsvector` (Spanish/English stemming) using the same RRF constant.

### Measuring freshness

A probe edits a marker article with a unique token (`FRESHNESS-<uuid>`) and polls each index with a real
search until the token is retrievable. First measurement (`make freshness-demo`, 20 probes, local, 8 GB
laptop): **p50 1.8 s, p95 ~2.1 s** for both Qdrant and pgvector, from the Admin API commit to a search hit.
The very first probe after a cold start took 48 s (JVM and model start-up), which is why the demo reports
the steady state and keeps the cold start as a separate number.

**Seen end to end** (`make freshness-story`, real stack, Groq through the gateway, recorded 2026-12-03): the same
question before and after an editor changes the daily limit through the Admin API. The edit was searchable 2.6 s after
the commit, and the next answer carried the new figure (first token 0.93 s before, 0.88 s after). The GIF replays the
real output; only idle pauses longer than 1.2 s are shortened.

![An edit shows up in the answer](docs/img/freshness-story.gif)

## Part IV — Retrieval & Generation

### Hybrid retrieval

**Concept.** A vector search finds text that *means* the same thing, even with different words. A keyword
search (BM25) finds the exact words, which is what you need for a figure, a plan name or a code. Each one
fails where the other works, so the platform runs both and merges the two rankings with **Reciprocal Rank
Fusion (RRF)**: a chunk that ranks high in either list rises, and a chunk that ranks high in both wins.

**Measured.** 476 questions generated from the product sheet (Spanish and English), each with the set of
articles that state the answer: plain questions, colloquial ones with typos, and exact-term ones such as
`Transferencias USD 5.000`. Recall@5 is the share of those articles found in the top 5 chunks; Hit@5 is
whether at least one was.

| Question kind | Dense only | Keyword only | Hybrid (RRF) |
|---|---|---|---|
| Plain | 0.90 | 0.97–1.00 | 0.97–0.98 |
| Colloquial + typos | 0.90 | 0.79–0.88 | **0.93–0.94** |
| Exact terms (figures) | 0.72 | 0.77–0.999 | **0.85–0.92** |

Dense search is the weak one on exact figures (0.72), keyword search loses on typos, and the hybrid is the
only configuration that is good on all three kinds. A caveat on the keyword numbers: the synthetic KB is
friendly to keywords because its questions reuse the article wording, so real traffic would favour dense
search more. The numbers are for comparing configurations, not a promise about production.

The optional **reranker** (a cross-encoder that re-scores the top 20 candidates) has its port and its place
in the `retrieve()` use case, and is off by default; no model is wired yet.

### Qdrant vs pgvector

Same 660 chunks, same e5 vectors, same questions (`make eval-retrieval`; 8 GB laptop, CPU, 476 queries):

| Store | Mode | Recall@5 | Hit@5 | MRR | nDCG@10 | search p50 | search p95 |
|---|---|---|---|---|---|---|---|
| Qdrant | dense | 0.839 | 0.996 | 0.963 | 0.830 | 8.5 ms | 27.4 ms |
| Qdrant | keyword | 0.846 | 0.989 | 0.920 | 0.826 | 7.7 ms | 26.4 ms |
| Qdrant | hybrid | 0.922 | 1.000 | 0.979 | 0.900 | 9.7 ms | 28.6 ms |
| pgvector | dense | 0.839 | 0.996 | 0.963 | 0.830 | 2.5 ms | 5.2 ms |
| pgvector | keyword | 0.960 | 0.992 | 0.971 | 0.936 | 7.3 ms | 13.6 ms |
| pgvector | hybrid | 0.944 | 0.998 | 0.978 | 0.917 | 10.2 ms | 18.6 ms |

What the comparison taught:
- **Dense results are identical** (0.839 on both): the vectors and the cosine distance are the same, which
  confirms the two indexes hold the same data.
- **pgvector's keyword side wins here** because Postgres stems words (`transferencias` matches
  `transferencia`) and the Qdrant sparse vector we send does not. The fix would be a stemmer on our side.
- **A real bug found by measuring:** the first pgvector keyword run scored 0.51, because the query required
  *every* word of the question to appear in a chunk. Joining the terms with OR took it to 0.96. A second
  one: opening a database connection per search made pgvector look 10× slower than it is; the adapter now
  keeps one read connection per thread.
- At 660 chunks both stores answer in single-digit milliseconds; the choice is not about speed at this size.
  Qdrant brings filtering and fusion server-side and scales out; pgvector keeps the data in the same
  transaction as the articles. The latency numbers will say more once the KB is 100× larger.

**The retrieval gate.** `make eval` runs in CI with no Docker and no model: it indexes the KB into an
in-memory BM25 index and fails if keyword Recall@5 drops more than 2 points below `eval/baseline.json`.
It catches regressions in chunking, tokenization and the generator. The dense and hybrid numbers above
need the real stack, so they are produced locally.

### Streaming with SSE

**Concept.** A language model produces an answer one token at a time. Waiting for the whole answer makes
the user stare at a blank screen, so the API sends each piece as it is generated. **Server-Sent Events
(SSE)** is the simplest way to do that over plain HTTP: the server keeps one response open and writes small
text events to it. The number that matters is **TTFT**, the time until the first token appears.

**How it works here.** `POST /ask` returns a `text/event-stream`. The events are always the same, whatever
the model: `status` (retrieving, generating), `token`, `citations` (only the sources the answer actually
cited, with title and last-updated date), `done` (token counts, TTFT and latency split into retrieval and
generation) and `error` (a code, never a stack trace). A `retract` event is reserved for M5, when a
groundedness check can take back text that was already shown (ADR-0005).

**Technical details.**
- A comment line (`: keep-alive`) goes out every 15 s of silence so proxies and Cloud Run do not cut an idle
  stream; `Cache-Control: no-cache` and `X-Accel-Buffering: no` keep anything from buffering it.
- **Cancellation is real.** If the client leaves (closes the tab, presses Stop) the server cancels the
  generator, which closes the HTTP call to the gateway, which stops the model. A test starts a real server,
  disconnects mid-stream and checks that the generation ended.
- The API never talks to a model provider. It asks the shared `llm-gateway` for an alias (`fast`) through its
  OpenAI-compatible endpoint, and the gateway picks the provider (mock, Ollama, a free tier) and applies
  cache, circuit breaker and budget. Swapping the model is a gateway configuration change.
- `rag_api` follows the same layering as the rest: the use case is `ragcore.application.rag.ask`, the HTTP
  layer only formats events.

**Measured.** Local, 20 questions, Qdrant + e5 on CPU + the real gateway with its deterministic mock model:
time to first token **p50 33 ms, p95 71 ms** on the server (retrieval alone: p50 17 ms), 56 ms / 101 ms seen by
the client. The mock model has no latency of its own, so this is the platform's overhead; the real TTFT will
be dominated by the LLM and is measured with a real model in M5 and M8.

One lesson from measuring end to end: the first run showed 2.7 s per request. Nothing in this repository was
slow: the gateway's own `.env` pointed its rate limiter at a Redis host that only exists in its Compose
stack, and every request waited for DNS and connection timeouts. A unit test would never have shown it.

### The agentic RAG graph

**Concept.** A plain RAG pipeline retrieves some text and asks the model to answer, whatever came back. An
*agentic* one makes decisions on the way: is what I retrieved actually useful? If not, can I search again
with other words? Is my answer supported by what I read? And if nothing supports it, it says so.

```
retrieve -> grade --(some relevant)--> generate -> check -> done
              |  (none)                              |
              v                                      +-- fails --> retract
          rewrite once -> retrieve again
              |  (still none)
              v
           abstain -> done
```

**How it works here.**
- **grade**: one model call scores all the retrieved chunks at once (not one call per chunk) and keeps the
  useful ones. An unreadable reply keeps everything and is counted, rather than abstaining over a formatting slip.
- **rewrite**: if nothing was useful, the model rephrases the question once (synonyms, the official term for
  the product) and the search runs again. The limit is configurable.
- **generate**: the answer is written only from the kept sources, numbered `[1]`, `[2]`, and streamed as it is produced.
- **check**: see the next section.
- Every answer closes with the date of the most recent source it cited, so freshness is visible to the user.

**Technical details.** The graph is LangGraph; nodes write the same SSE events as the basic RAG (they go out
through LangGraph's custom stream), so the API and the UI did not change. Three switches exist to measure what
each stage costs and buys: `GRADE`, `VERIFY`, `MAX_REWRITES`, plus `AGENT=basic` for the one-shot version.
Cancelling the request cancels the node that is running, and with it the model call.

### Why the system abstains

The promise is **cite or abstain**. The system answers only when it can point at a source, and otherwise says
it does not know. There are three ways to end up abstaining:

1. **No relevant sources**: the retrieved chunks did not help, even after one rewrite. The model is never asked to generate.
2. **Uncited answer**: the model wrote an answer that cites nothing. It is retracted. A citation is `[1]`, a
   group `[1, 2]` or the full-width `【1】` that gpt-oss writes by itself; any of them counts.
3. **Ungrounded answer**: a sentence states a number that none of the sources states. It is retracted.

The third check needs no model. In this domain (fees, limits, deadlines) the typical failure of a generated
answer is a wrong figure, and a wrong figure is checkable with plain code: every number in the answer must
appear in the sources (`5.000`, `5,000` and `5 000` count as the same number). It is free, deterministic and adds no
latency. What it cannot judge is a sentence with no figures; an NLI model could, and the port for it is left
open. It was **not built**: the judge found no unsupported answer among the 24 that stayed on screen, so there is no
measured gap for it to close. If a larger sample finds one, that is the next component. The check can be switched
off to measure its benefit.

**Stream, then retract.** Tokens are streamed while the model writes, which keeps the first token fast, but the
check can only run on the complete answer. So the user may briefly see text that is then taken back with a
`retract` event, which replaces it with the abstention. The alternative, verifying first, delays every answer.
The retraction rate is measured; if it is high, the default flips (ADR-0005). With the free-tier model it is 0.00
on answerable questions (see the final test), so the default stays.

### Evaluation harness

**What is measured.** Questions are generated from the same product sheet as the articles, so every answer is
known in advance. Kinds: plain, colloquial with typos, **multi-hop** (two facts in one question) and
**unanswerable** (a mortgage when only personal loans exist, bitcoin fees, the weather). Per answer:

| Metric | How it is computed |
|---|---|
| Correct | the expected figures appear in the final text; for unanswerable questions, the system abstained |
| Abstention precision / recall / F1 | positives are the unanswerable questions |
| False abstention | abstained on a question the KB answers |
| Cites | an answer that stays on screen has at least one citation |
| Citation precision | cited articles that are in the ground truth |
| Figure hallucination | a number outside the ground-truth articles was shown, even if retracted afterwards |
| TTFT, total latency, tokens | from the `done` event |

None of these needs a judge model. The harness runs the same questions through several configurations of one
system (`basic`, `agent`, `agent-noverify`, `agent-nograde`) so each stage's cost and benefit can be read off the table.

**Two ways to run it.**
- `make eval` runs in CI with no model: the whole agent with a deterministic *extractive reader* (it grades by
  word overlap and answers by quoting the best sources) over an in-memory index. It checks the pipeline's
  **shape** (answers cite, nothing errors, unanswerable questions abstain) and fails if the correctness it
  reaches drops more than 2 points. On the 60-question sample it answers every plain and colloquial question
  correctly, abstains on every unanswerable one, and gets 1 of 3 multi-hop questions right (it only quotes the
  two best sources). It says nothing about the quality of a language model.
- `make eval-full` runs against the real stack (Qdrant, the e5 model, the gateway) with a real model, records
  numbers only (never document or answer text) to a JSONL file and to MLflow if it is installed, and writes
  the comparison table.

**Measured result** (60 questions, seed 7; answers by `qwen3:1.7b`, judge `gemma3:4b`, both local through the
gateway, one model in memory at a time on an 8 GB machine; `docs/results/m5/`):

| Config | Correct (answerable) | Abstention F1 | False abstention | Cites | Retracted | TTFT p95 | Total p95 |
|---|---|---|---|---|---|---|---|
| basic | 1.00 | 0.00 | 0.00 | 0.93 | 0.00 | 5.7 s | 6.5 s |
| agent | 1.00 | 0.59 | 0.00 | 1.00 | 0.08 | 13.5 s | 14.6 s |
| agent-noverify | 1.00 | 0.59 | 0.00 | 1.00 | 0.08 | 14.3 s | 14.8 s |
| agent-nograde | 0.98 | 0.63 | 0.02 | 1.00 | 0.12 | 8.3 s | 8.8 s |

What it says, without dressing it up: every config answers every answerable question, and no figure outside the
sources was ever shown (hallucination 0.00). The plain pipeline **never abstains**: given an unanswerable
question it answers from the nearest article (abstention recall 0.0). The agent abstains on about 42 % of them
(correct rate on that kind 0.42 vs 0.00) and always cites, at roughly 2.3x the latency. The ablations are
within noise on this sample: `agent-noverify` is the same as `agent` (the figure check never fired), and
dropping the grader costs one wrong answer and a false abstention but saves about 5 s at p95, so with a 1.7B
model the grader is the expensive and least effective stage. The latency is the local CPU model, not the design.
The first judge (`gemma3:4b`) marked 43 of 55 answers as supported and 12 as not, but it did not pass the kappa check (see below); with the judge that did pass (`gpt-oss-120b`), 53 of 55 are supported and 2 are not.

### Judge validation

Some qualities (is every claim supported, not just every number) need a judge model. A judge is only trusted
if it agrees with a person: `make eval-full` writes 60 answers to `to_label.csv`, you fill in `yes`/`no`, and
`make judge-kappa` computes Cohen's kappa between your labels and the judge's. The judge counts for
conclusions only if kappa >= 0.6, a threshold fixed before measuring; below it, its numbers are reported as
signals. **Result: kappa = 0.79 on 55 answers with `gpt-oss-120b` (Groq free tier, through the gateway) as judge, above the threshold, so its verdicts count.** It said "yes" to 53 answers and "no" to 2; it agrees with the labels on 54 of 55, and both of its "no" match a "no" label (it catches 2 of the 3). The first judge, `gemma3:4b`, scored kappa 0.34 (0.24 against the first label set): it said "no" to 9 answers that were supported. Two things changed between those runs, and they were not separated: the judge model, and a bug in the judge input. The answer kept its `[n]` markers, which number the sources the answering model saw, while the judge was shown only the cited subset renumbered from 1, so a correct answer citing `[4]` looked wrong next to two sources. The judge now removes the markers before judging (citation accuracy is scored by its own metric). Caveats: the sample has only 3 "no" labels, so the kappa has a wide error margin; the labels were written by models (Claude Sonnet 5.5 and an Opus 5.5 subagent, which differ in 1 row of 55), not by a person; and the judge and the labelers are all LLMs, so they can share blind spots. A human pass remains open (`docs/results/m5/to_label.csv` keeps the labels; the verdicts of both judges are in `judged.json` and `judged.gemma3-4b.json`). Re-run with `uv run python scripts/rejudge.py --model <groq model>` (about 20 minutes at the free-tier rate).

### Observability

Three Grafana dashboards are provisioned from files (no clicking): **K1** freshness and ingestion (p95 edit →
retrievable, lag, failed batches), **K2** answers (time to first token, abstention and retraction rate,
retrieval p95), **K3** cost and cache (tokens, cache hit rate, budget left, fallbacks, breaker state). Metrics
are numbers and labels only, never question or answer text. Prometheus also evaluates five alert rules
(`observability/alerts.yml`: freshness p95, growing ingest lag, failing batches, retraction rate, gateway budget
above 80 %). A test (`tests/test_observability.py`) fails if a dashboard or alert uses a metric nobody exports.

`make obs-demo` runs the K2/K3 half on an 8 GB machine (Qdrant + Prometheus + Grafana in Docker, API and
gateway on the host, mock model): 166 questions in 3 minutes, all five alert rules loaded and healthy.

![K2 answers](docs/img/grafana-k2-answers.jpg)
![K3 cost and cache](docs/img/grafana-k3-cost-cache.jpg)

### Cost engineering

Every model call goes through the gateway, which caches answers. A cached answer must not outlive the document
it came from ([ADR-0003](docs/adr/0003-cache-invalidation-after-indexing.md)): after a batch is written to both indexes, and
before versions are recorded, ingestion asks the gateway to drop entries tagged with the edited `doc_id`s. If
the call fails, the batch is retried. The integration test `tests/integration/test_m6_cache.py` proves it: the
same prompt is served from cache until the invalidation runs, then it is a miss.

Measured in the demo (mock model, 6 repeated questions, so an upper-bound style workload): **158 hits of 332
lookups = 47.6 % hit rate**. Money saved is $0 here because the mock provider is free; the real saving is
measured in the final test (M8).

### Final test, local rehearsal

The same agent on the same real stack (Postgres + Qdrant in Docker, the e5 model, the gateway), with a free-tier
model instead of a local one: Groq `openai/gpt-oss-20b`, through the gateway, **$0** (`make final-test-local`;
the provider key stays in the gateway's own `.env`). It is the dress rehearsal of the Cloud Run test, minus Cloud Run.

**First measured result** (30 questions, stratified: 12 plain, 6 colloquial, 6 multi-hop, 6 unanswerable; seed 11;
15.6 minutes, 63 gateway calls, 24k tokens in and 5.6k out, no call failed, cost $0). The cause of the weak numbers
was found afterwards and is described below the table:

| Metric | Value |
|---|---|
| Correct, answerable questions | 0.67 (plain 0.50, colloquial 0.67, multi-hop 1.00) |
| Correct, unanswerable questions (abstained) | 1.00 |
| Abstention precision / recall / F1 | 0.43 / 1.00 / 0.60 |
| False abstention | 0.33 |
| Cites / citation precision | 1.00 / 1.00 |
| Figure hallucination (a number outside the sources, even if retracted) | 0.25 |
| Answers retracted after streaming | 0.47 |
| TTFT p50 / p95 | 1.29 s / 1.63 s |

On this first run the agent never answered an unanswerable question and always cited, and the first token arrived
in about 1.3 s, ten times faster than the local CPU model. But it was **too strict**: a third of the answerable
questions ended in an abstention and almost half of the answers were retracted. I first guessed the groundedness
check was rejecting the figures of longer answers. That guess was wrong, and what found the real cause was adding
numbers to the evaluation instead of reading answers.

**What was really happening.** The evaluation now counts every abstention and retraction by reason and by
question kind, and records, per answer, how it writes its citations (counts only, never the text). Every one of the
15 non-answers of that run was `uncited`; none was `ungrounded` and none was `no_relevant_sources`. A rerun that
recorded the citation format showed that the 7 answerable questions that were retracted (6 in English, 1 in
Spanish) had cited with the full-width `【1】` instead of `[1]`, which the agent did not recognise. The "figure hallucination" of 0.25 was the same bug: the digit inside `【3】` was read as an invented
figure. Two more slips showed on a second sample: a grouped `[4, 5]` and a thousands separator written with a
space, `5 000`, read as the numbers 5 and 000. The model was answering correctly; our parser was not reading it.

All three were fixed in one shared parser (`ragcore.domain.grounding`), with unit tests, and the same agent and model
were measured again on three samples of 30 questions (seeds 11 and 12 were used while fixing; **seed 13 was not
looked at before it ran**):

| Sample (30 questions) | Correct, answerable | False abstention | Abstention precision / recall | Figure hallucination | Retracted, all / answerable | TTFT p95 |
|---|---|---|---|---|---|---|
| Seed 11, first run, before the fixes | 0.62 | 0.38 | 0.40 / 1.00 | 0.25 | 0.50 / 0.38 | 1.56 s |
| Seed 11, after | 1.00 | 0.00 | 1.00 / 1.00 | 0.00 | 0.20 / 0.00 | 1.77 s |
| Seed 12, after | 1.00 | 0.00 | 1.00 / 1.00 | 0.00 | 0.20 / 0.00 | 1.44 s |
| Seed 13, after (fresh) | 1.00 | 0.00 | 1.00 / 1.00 | 0.00 | 0.20 / 0.00 | 1.90 s |

(The first table above is the same seed measured earlier: 0.67 and 0.33 against 0.62 and 0.38 here. That gap is the
model's own sampling, a useful reminder of how little 30 questions can pin down.) The 6 retractions that remain in
every sample are the 6 unanswerable questions, and they are the system working: the model does not say "I don't
know" by itself, it answers without citing, and the citation rule retracts it. Citation rate and citation
precision are 1.00 in all samples; the answers are about 175-190 tokens long.

How far to trust it. This is 90 questions from one knowledge base and one free-tier model, and one error moves a rate
by 3 points, so 1.00 means "no failure in these samples", not "never fails". Two of the three samples were used to find
the bugs.

**Faithfulness beyond figures.** One more run of seed 11 (same numbers: 1.00 correct, 0.00 false abstention, no
failed question) kept the 24 answers that stayed on screen, and the judge validated above (`gpt-oss-120b`) read each
one against the sources it cited: **24 of 24 supported, none unsupported**. Read it with its limits: the judge says
"yes" to most answers (53 of 55 in its validation set), so a run of all yes is expected from a good agent and is
also what a lenient judge would give; and it is one sample of 24. It is a sign that the figure check is not hiding
unsupported sentences, not a proof.

Getting these numbers took several attempts, which is itself a finding about free tiers. Gemma 4 on Google leaked its
reasoning into the answer and stalled the stream. Groq's daily token quota ran out during repeated runs: the
upstream HTTP 429 reached the client as a 503 (`all_providers_unavailable`), which made two runs 45 % and 81 %
errors. The final script checks the quota with one request before it starts, asks again after a pause when a
question fails, and prints one progress line per question. A free tier is fine for a rehearsal and not for
repeating a large evaluation in one day.

### Final test through a public tunnel (index in the cloud)

GCP needs a card that was not accepted, and Hugging Face Docker Spaces turned out to be paid for free accounts, so
before the AWS run (see [`RESULTS.md`](RESULTS.md)) this was the closest thing to a cloud host. What was run (`make final-test-tunnel`, $0, no account):
the image that would have run on the Space (query API + gateway in one container) runs
on this laptop; the index is a **Qdrant Cloud** free cluster (340 articles, 660 chunks); the model is Groq's free
tier; a Cloudflare quick tunnel gives it a public URL, and the same 30 questions go over HTTP/SSE through that
URL. It measures the real network path and a cloud index. It does **not** measure a cloud host's cold start or
its CPU, and the container shares a laptop with everything else.

| Metric | Local stack | Tunnel + Qdrant Cloud |
|---|---|---|
| Correct, answerable questions | 0.67 | 0.67 |
| Abstention precision / recall | 0.43 / 1.00 | 0.43 / 1.00 |
| False abstention | 0.33 | 0.33 |
| Figure hallucination | 0.25 | 0.21 |
| Answers retracted after streaming | 0.47 | 0.43 |
| Cites / citation precision | 1.00 / 1.00 | 1.00 / 1.00 |
| Failed questions | 0 | 0 |
| TTFT p50 / p95 | 1.29 s / 1.63 s | 2.02 s / 2.60 s |

This tunnel run was made before the citation fixes above, so it shows the old behaviour on both sides; it has not
been repeated with the fixed agent. The answers behave the same (small differences are the model's sampling on n=30), and the first token takes about
0.7 s longer: the trip to the tunnel and to Qdrant Cloud in another region. A cold start was not measured: the
container was already running when the questions began.

### Final test on AWS (a real cloud host)

The same container as the tunnel run (query API + gateway) ran on **one EC2 `t3.small` on the AWS Free Plan**,
created with Terraform ([`infra/aws`](infra/aws/), [ADR-0006](docs/adr/0006-aws-free-plan-for-the-final-test.md)): 8
resources (the instance with IMDSv2 only, a security group open only to the owner's IP, a least-privilege IAM role, a
private S3 bucket with the code bundle), the three secrets in SSM Parameter Store and never in Terraform state, no NAT,
load balancer or managed database. The index stayed in Qdrant Cloud and the model was Groq's free tier; 30 questions
went from a laptop over the public internet, after the citation fixes.

| Metric | AWS |
|---|---|
| Correct, answerable / unanswerable (abstained) | 1.00 / 1.00 |
| False abstention | 0.00 |
| Cites / citation precision / figure hallucination | 1.00 / 1.00 / 0.00 |
| Errors | 0 |
| TTFT p50 / p95 | 996 ms / 1,697 ms |

Two honest limits: a true cold start (stop and start the instance) was not measured, because the image was already
built when the questions began; and the plan's target of TTFT p95 under 1.5 s warm was missed (1.7 s), which is the
free-tier model's latency. Full detail in [`RESULTS.md`](RESULTS.md).

## Part V — Proof

- **Tests:** 286 unit tests run in CI with no Docker or network; 36 integration tests run against real Postgres,
  Redpanda, Qdrant and the gateway (`make test-integration`).
- **Measurements:** every number above has a command (`make freshness-demo`, `eval-retrieval`, `ttft-demo`,
  `eval-full`, `final-test-local`, `final-test-tunnel`); raw results go to `docs/results/` (not committed, numbers only).
- **Dashboards:** K2 and K3 captures in `docs/img/`.
- **Cloud run:** 30 questions against an EC2 instance on AWS, all correct, 0 errors (`RESULTS.md`).
- **Not proven yet:** a true cold start on the cloud host, a human-validated judge, the NLI verifier
  (not built: no measured need on 24 judged answers), and any run larger than 30 questions with the free-tier model.

## Part VI — Run It Yourself

```bash
python scripts/doctor.py
uv sync --all-packages --dev
uv run pytest -q                    # unit tests: domain rules, admin API, relay, KB generator
make test-integration               # M1: real Postgres + Redpanda, own ports (needs Docker)
make up PROFILE=ingest              # Postgres+pgvector, Qdrant, Redpanda, Admin API, relay, Spark job
make kb-seed                        # generate the 340 articles and PUT them through the Admin API
make freshness-demo                 # 20 probes, prints p50/p95 of edit -> retrievable
make freshness-story                # ask, edit the articles through the Admin API, ask again (docs/DEMO.md)
make reindex                        # blue/green re-index (new Qdrant collection + alias swap)
make api                            # query API on :8001 (UI at /, POST /ask streams SSE)
make ttft-demo                      # question -> answer over the real stack, prints time to first token
make eval-full                      # basic vs agent vs ablations on the real stack (needs a model behind the gateway)
make judge-kappa                    # agreement between your 60 labels and the LLM judge
make eval                           # retrieval gate (no services needed)
make eval-retrieval                 # Qdrant vs pgvector comparison table (needs Docker + the model)
```

The embedding model is not in the repository. Download `onnx/model_qint8_avx512_vnni.onnx` and
`onnx/tokenizer.json` from `intfloat/multilingual-e5-small` on Hugging Face into
`models/multilingual-e5-small/` (about 135 MB).

If another stack already uses ports 5432, 9092 or 8000, override them:
`POSTGRES_PORT=15432 REDPANDA_PORT=19092 ADMIN_PORT=18000 make up PROFILE=ingest`.

## Part VII — Reflection

- **Measuring found the bugs.** A retrieval score of 0.51 turned out to be a query that required every word of the
  question; a database that looked 10x slower was opening a connection per search. Neither showed in unit tests.
- **Count the failures by reason before tuning anything.** A third of the answerable questions ended in an
  abstention, and I blamed the groundedness check. Splitting the abstentions by reason showed none came from it:
  all were citations written as `【1】`, a format our parser did not read. Three small format fixes took the
  answerable questions from 0.62 to 1.00 correct. The same bug had inflated the "hallucination" rate, so earlier
  numbers in this repository were wrong in the direction of making the system look worse, and they are corrected
  above. The lesson is to test a parser against what the real model writes, not against what the prompt asks for.
- **A judge must be validated, and its input checked.** The first judge scored kappa 0.34. We also found a bug of ours
  (the judge saw citation numbers that did not match its sources) that probably contributed; after fixing it and
  using a larger model the kappa is 0.79 (the two changes were not measured separately). Both the judge and the labels are LLMs, so a human pass on the labels is still open.
- **Free tiers are for rehearsals.** Quotas ended several runs, and one provider's model leaked its reasoning into
  the answers. The final script now checks quota first and retries, and the plan keeps cost at $0.
- **What I would do differently:** write the per-question progress line and the quota preflight on day one; they
  cost ten lines, and their absence cost me five wasted runs.

## License
MIT
