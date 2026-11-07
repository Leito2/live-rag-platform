# 📡 Live RAG Platform

> RAG over a knowledge base that changes: Postgres outbox/CDC → Kafka → Spark Structured Streaming → Qdrant + pgvector,
> an agentic LangGraph retriever that cites or abstains, token streaming over SSE, and a final test on Cloud Run with
> a free-tier LLM. **Headline (to be measured):** _index freshness p95 {F}s, faithfulness {G}, total cloud cost $0._

**Status:** 🟡 M0 bootstrap. Full design in [`PLAN.md`](PLAN.md) (Spanish). Courses behind it: Stream engines
(Spark for ML ingestion), LLM Token Streaming, Grafana & latency engineering (Learning vault).

## TL;DR — Results at a Glance
## Part I — The Big Picture
### 1. The Problem: Stale RAG in a Regulated Domain
### 2. Core Concepts Primer
RAG · embeddings & ANN indexes · hybrid search & RRF · CDC & the outbox pattern · micro-batch streaming ·
agentic RAG (grading, rewriting, abstention) · groundedness · SSE & TTFT · semantic caching · cost engineering
### Key technologies at a glance
- **CDC with an outbox** — every change in the knowledge base becomes an event, without losing any.
- **Spark Structured Streaming** — processes those changes in small batches to update the indexes.
- **Qdrant and pgvector** — two vector databases, compared on the same data.
- **Agentic RAG** — answers with citations, or says it does not know.
- **SSE (Server-Sent Events)** — the answer is streamed to the user as it is generated.
- **BigQuery** — analytics on freshness, cost and knowledge gaps, within the free tier.
### 3. What This Project Demonstrates · 4. Architecture · 5. Design Decisions · 6. Journey of a Change · 7. Journey of a Question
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

## Part IV — Retrieval & Generation · Part V — Proof
## Part VI — Run It Yourself

```bash
python scripts/doctor.py
uv sync --all-packages --dev
uv run pytest -q                    # unit tests: domain rules, admin API, relay, KB generator
make test-integration               # M1: real Postgres + Redpanda, own ports (needs Docker)
make up PROFILE=ingest              # Postgres+pgvector, Qdrant, Redpanda, Admin API, relay, Spark job
make kb-seed                        # generate the 340 articles and PUT them through the Admin API
make freshness-demo                 # 20 probes, prints p50/p95 of edit -> retrievable
make reindex                        # blue/green re-index (new Qdrant collection + alias swap)
```

The embedding model is not in the repository. Download `onnx/model_qint8_avx512_vnni.onnx` and
`onnx/tokenizer.json` from `intfloat/multilingual-e5-small` on Hugging Face into
`models/multilingual-e5-small/` (about 135 MB).

If another stack already uses ports 5432, 9092 or 8000, override them:
`POSTGRES_PORT=15432 REDPANDA_PORT=19092 ADMIN_PORT=18000 make up PROFILE=ingest`.

## Part VII — Reflection

## License
MIT
