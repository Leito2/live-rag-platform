# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project state

Live RAG Platform: RAG over a knowledge base that changes (Postgres outbox/CDC → Redpanda/Kafka → Spark Structured Streaming → Qdrant + pgvector, agentic LangGraph retriever that cites or abstains, SSE token streaming, final test on Cloud Run with a free-tier LLM).

**M0–M6b are done in code and measured, M7 (GCP) is code only, M8 ran on AWS.** M5 ran with real local models (`qwen3:1.7b` answers, `gemma3:4b` judge; results in the README); the judge validated at kappa 0.79 with `gpt-oss-120b` (`scripts/rejudge.py`; labels by LLMs, a human pass is still open). M6 (metrics, K1–K3 dashboards, alerts, cache invalidation) was verified with `make obs-demo` and the M6 integration test. M6b is the BigQuery exporter (`services/analytics_exporter`, package `rag_analytics`, injected client, tested without GCP). M7 is Terraform + Cloud Run image + manual deploy workflow, never applied (`make tf-plan` validates only; Terraform 1.17 is installed on the owner's machine). M8's local rehearsal (`make final-test-local`: 30 questions, Groq gpt-oss-20b via the gateway, $0; numbers in the README) is measured; the Cloud Run run needs the owner's GCP account, and plan B (Hugging Face Space) is dead because Docker Spaces are paid for free accounts; plan A ran on 2026-11-23 (AWS Free Plan, `infra/aws`, ADR-0006: owner's `terraform apply`, 30 questions via `scripts/final_test_remote.py`, all answerable correct, 0 errors, TTFT p95 1.7 s; `docs/results/m8/aws.json`; `terraform destroy` is the owner's step; no true cold start measured; summary in `RESULTS.md`); plan C ran: the Space image on this machine behind a Cloudflare quick tunnel with the index in Qdrant Cloud (`make final-test-tunnel`, `scripts/final_test_tunnel.py`, `infra/space/`, `.env.space` git-ignored for the keys; numbers in the README); all in `docs/FINAL_TEST.md`; see also `docs/OVERNIGHT.md`. Other directories (`bench`, `infra/{qdrant,redpanda,debezium}`) contain only `.gitkeep` placeholders. What actually exists: `packages/ragcore`, `services/admin` (Admin API, package `rag_admin`), `services/outbox_relay` (`rag_outbox_relay`), `services/freshness_probe` (`rag_freshness`), `services/analytics_exporter` (`rag_analytics`), `services/api` (`rag_api`: FastAPI SSE + minimal UI, composition root `rag_api.main:build_app`), `ingest/spark` (`rag_ingest`: Spark job, composition root, reindex), `eval/` (`rag_eval`: metrics, runner, in-memory BM25 index, CI gate, Qdrant vs pgvector comparison), `kb/` (`product_sheet.yaml` + generator/seeder `kbgen`, including `kbgen.questions` with ground truth), `infra/postgres/init.sql`, `infra/python.Dockerfile`, `infra/gcp/*.tf`, `analytics/sql/*.sql`, `docker-compose.yml`, `scripts/doctor.py`, and the tests. Don't assume a service exists because `PLAN.md` or `README.md` describes it.

**`PLAN.md` (Spanish) is the source of truth for design.** Code comments cite it by section (e.g. "PLAN.md §4.3, ADR-2"). Read the relevant section before building a component: ADRs are in §2.2, event/table schemas in §2.3, the milestone list with acceptance criteria in §12 (M0–M10), risks in §13, v2 additions in §14, BigQuery analytics in §15. **§16 records the latest decisions (MVP scope, $0 cloud, D1–D3) and overrides earlier sections where they conflict**; the newer ADRs live in `docs/adr/`. `README.md` is written in English and is progressive (concepts first, technical detail last); keep new README sections consistent with that skeleton (PLAN §11.2).

## Commands

Python 3.12+, managed with `uv` (workspace). `make` is optional on Windows; each target is a thin wrapper.

```bash
python scripts/doctor.py           # pre-flight checks (stdlib only): uv, docker, RAM, disk, free ports  (make doctor)
uv sync --all-packages --dev       # install everything                                                  (make setup)
uv run pytest -q                   # all tests                                                           (make test)
uv run pytest packages/ragcore/tests/test_chunks.py::test_point_ids_are_deterministic_and_distinct -q   # single test
uv run ruff check .                # lint (CI runs this)                                                 (make lint)
uv run ruff format .               # format                                                              (make fmt)
make up PROFILE=full-lite          # docker compose profile: ingest | serve | full-lite
make down
make test-integration              # M1: real Postgres + Redpanda in Docker (project ragm1, ports 15432/19092)
make freshness-demo                # 20 probes against the running stack, p50/p95 of edit -> retrievable
make freshness-story               # step 6: ask, edit two articles via the Admin API, ask again (for a screen recording; docs/DEMO.md; unit-tested, not yet run live)
make reindex                       # blue/green: new Qdrant collection from `articles`, swap alias kb_live
make api                           # M4: query API on :8001 (needs Qdrant, the model, a gateway key)
make ttft-demo                     # M4: question -> SSE over the real stack (project ragm4, ports 15436/16336, gateway on 18088, API on 18001), prints TTFT
make eval-full                     # M5: basic vs agent vs ablations on the real stack; writes docs/results/m5/ (numbers only in runs.jsonl)
make judge-kappa                   # M5: Cohen's kappa between docs/results/m5/to_label.csv (your labels) and judged.json
make obs-demo                      # M6: K2/K3 dashboards with real traffic on 8 GB (--keep: create observability/obs-demo.stop to end it)
make final-test-local              # M8: 30 questions through the gateway with Groq gpt-oss (keys stay in ../llm-gateway/.env; preflight aborts if the free quota is spent); numbers to docs/results/m8/
make space-build                   # final-test plan B: Hugging Face Space repo in dist/space (infra/space; steps in docs/FINAL_TEST.md)
make index-cloud                   # KB into Qdrant Cloud (QDRANT_URL/QDRANT_API_KEY from the environment)
make final-test-remote             # question set over HTTP against SPACE_URL/API_URL (HF_TOKEN for a private Space)
make final-test-tunnel             # plan C: Space image in local Docker + Cloudflare quick tunnel + Qdrant Cloud (keys in .env.space), numbers to docs/results/m8/tunnel.json
make analytics-export              # M6b: Postgres -> Parquet -> BigQuery (needs GCP)
make eval                          # retrieval gate (CI): lexical Recall@5 may not fall >2 points vs eval/baseline.json; `python -m rag_eval.gate --update` after an intentional change
make eval-retrieval                # M3: Qdrant vs pgvector x dense/lexical/hybrid on the real stack (project ragm3, ports 15435/16335)
make kb-seed                       # generate kb/product_sheet.yaml -> 340 articles -> PUT via Admin API (ADMIN_URL)
make tf-plan                       # `terraform init -backend=false && terraform validate` only — never apply
```

CI (`.github/workflows/ci.yml`) runs exactly: `uv sync --all-packages --dev`, `uv run ruff check .`, `uv run pytest -q`. No Docker, GCP, or network services are available in CI. Tests marked `integration` are deselected by default (`addopts = "-m 'not integration'"`), so CI skips them. Host ports are overridable through `POSTGRES_PORT`, `REDPANDA_PORT`, `ADMIN_PORT`: another stack (P1) may hold 5432/9092, and Windows reserves some ranges (check `netsh interface ipv4 show excludedportrange protocol=tcp`). `make gcp-final-test` only prints the manual steps and exits 1.

Ruff: line length 110, rules `E,F,I,UP,B`, `ragcore` is first-party for isort. `.editorconfig`: 4-space Python, 2-space for yml/json/md/sql/tf, LF endings.

## Architecture (big picture)

Two flows share one codebase, and **the shared package `ragcore` is what keeps them consistent**:

- **Ingest path:** Postgres `articles` + `outbox` are written in one transaction (transactional outbox, ADR-1) → relay publishes `KBChange` events to topic `kb-changes` (key `doc_id`) → Spark `foreachBatch` (2s micro-batches) chunks, embeds per batch, and upserts/deletes in **both** Qdrant and pgvector with identical vectors (ADR-4).
- **Query path:** FastAPI SSE → LangGraph agent (hybrid retrieve → grade → rewrite → generate with citations → groundedness check → abstain) → always through the separate `llm-gateway` project (ADR-6; semantic cache, circuit breaker, budget cap). The API never calls Anthropic directly.

Invariants that span multiple files — preserve them:

- **Deterministic point IDs** (`ragcore.domain.chunks.point_id` = `uuid5(NAMESPACE, "doc_id#chunk_index")`; `Chunk.point_id` derives it, never stores it): the same ID is used in Qdrant and `kb_chunks.point_id`, which makes replays idempotent (at-least-once streaming → effectively exactly-once). Changing `NAMESPACE` or the key format invalidates every existing index.
- **Chunking must be identical at ingest and query time**, so it lives only in `ragcore` (`chunk_markdown`: split on `#`–`###` headings, then by `max_chars`, each chunk prefixed with `title › heading`).
- **Versioning/cleanup (ADR-3):** events carry `doc_version`; ingestion ignores versions lower than the indexed one (`indexed_versions` table), deletes leftover chunk indexes when a doc shrinks, and a `delete` op removes all of a doc's points.
- **Outbox (M1):** `ragcore.domain.articles` owns the version rules (every change, delete and restore included, bumps `doc_version` by 1; identical content emits nothing; `event_id = "{doc_id}#v{version}"`). `rag_admin.store_pg.PgStore` writes article + outbox row in one transaction under a per-`doc_id` advisory lock. The relay (`relay_once`) publishes, flushes, and only then marks rows `sent_at`: at-least-once, never lost, duplicates share an `event_id`.
- **Indexing (M2):** `ragcore.application.indexing.process_batch` is the whole micro-batch (latest version per doc, drop stale/replayed, deletes, batch embeddings, upsert into every index, trim leftovers, record versions LAST). Spark `foreachBatch` (`rag_ingest.job`) only calls `handle_raw_batch`. Writers and readers use the Qdrant alias `kb_live`; `make reindex` swaps it blue/green. The e5 ONNX model lives in `models/multilingual-e5-small/` (git-ignored; see README). Spark runs in Docker (decision D1); the image is built from `ingest/spark/Dockerfile` (Debian 12 + Java 17 + pyspark 3.5.4 + baked-in Kafka JARs).
- **Retrieval (M3):** `ragcore.application.retrieve` embeds the question, calls `VectorIndex.search` and optionally a `Reranker` (port only; no model wired, off by default). `SearchQuery.mode` (`hybrid|dense|lexical`) exists to measure each side alone. pgvector's lexical side ORs the terms (`plainto_tsquery` with `&` → `|`); `websearch_to_tsquery` ANDs them and drops recall from 0.96 to 0.51. Reads reuse one connection per thread. The CI gate (`rag_eval.gate`) uses an in-memory BM25 index, so it needs no service or model.
- **Query path (M4):** `ragcore.application.rag.ask` is an async generator of `StreamEvent`s (`status, token, citations, done, error`; `retract` arrives in M5 and the LangGraph agent replaces its body without changing the contract). It abstains without calling the model when retrieval returns nothing, cites only the `[n]` the answer used, and closes the model stream if the consumer stops (cancellation). `ChatModel` (port) is implemented by `GatewayChatModel` (OpenAI-compatible SSE to the sibling `llm-gateway` repo, alias `fast`). `rag_api.sse.with_heartbeat` emits a comment every 15 s and closes the source when the client leaves. The e2e test `tests/integration/test_m4_api.py` runs the gateway from `../llm-gateway/.venv` with a temp routes/clients file; it forces `GW_RATE_LIMIT_BACKEND/GW_BUDGET_BACKEND=memory` because the gateway's `.env` points them at a Redis host that does not resolve outside its compose (2.7 s per request). Async tests use `pytest.mark.anyio` with an `anyio_backend` fixture (no extra plugin).
- **Agent (M5):** `ragcore.application.agent.ask_agent` is a LangGraph graph (retrieve → grade → rewrite≤1 → generate → check → finish | abstain). Nodes emit `StreamEvent`s via `get_stream_writer`, consumed with `stream_mode="custom"` inside `aclosing`, so cancelling the consumer cancels the running node and the model call. `AgentConfig(grade, verify, max_rewrites)` are the ablation switches. Abstain reasons: `no_relevant_sources`, `uncited` (always retracted), `ungrounded` (`ragcore.domain.grounding.unsupported_claims`: every number of a sentence must appear in the sources; separators ignored). An unreadable grader reply keeps all sources (`grade_failures`). In `rag_eval`: `generation.py` (events → `Score` → `summarize`, no judge needed), `extractive.py` (deterministic stand-in LLM for the CI gate), `gate.py` (`make eval`: lexical Recall@5 + extractive-agent shape/correctness vs `eval/baseline.json`; `--update` after an intentional change), `full.py` (`make eval-full`), `tracking.py` (numbers only; JSONL always, MLflow if importable), `judge.py` (yes/no judge, Cohen's kappa, threshold 0.6). `kbgen.questions.generate_eval_questions` adds multi-hop and unanswerable questions with `expected` figures and `abstain`.
- **Event contract** (`ragcore.domain.contracts.KBChange`) is the same whether it comes from the Python outbox relay (8 GB "lite") or Debezium (`⏳16GB`). `SSEEvent` fixes the stream event names: `status, token, citations, retract, done, error`.
- `infra/postgres/init.sql` (`articles`, `outbox`, `kb_chunks` with `vector(384)` + a `tsv` generated with the `spanish`/`english` config per `locale`, `indexed_versions`, `freshness_events`, `qa_log`) must stay in sync with the contracts and the embedding dimension (e5-small, 384 — marked "verify in M2").

Resource/cost constraints that shape choices: everything must fit in 8 GB (`docker-compose.yml` sets per-service `mem_limit`; profiles `ingest`/`serve`/`full-lite`); spend is **$0 for the whole project, final test included** (ADR-0004): `mock`/`ollama` in dev, a free-tier provider (Gemini or Groq) through the gateway in M8, never Haiku; GCP runs inside the free trial, created just before M7, and Terraform is plan/validate only until then. Vertex AI Pipelines is out (no free tier); KFP runs with `kfp.local`. The `llm-gateway` compose service builds from `../llm-gateway` (a sibling repo, not in this one).

### Code architecture: hexagonal-lite ([ADR-0002](docs/adr/0002-hexagonal-lite.md))

The repo root stays organized by deployable unit. Inside `ragcore`, the API and the Spark job, dependencies point inward only:

- `ragcore/domain/`: pure rules and types (chunking, IDs, versioning, wire contracts). stdlib + pydantic only.
- `ragcore/ports.py`: `Protocol`s the application needs (`Embedder`, `VectorIndex`; `ChatModel` arrives in M4, `CacheInvalidator` in M6 per ADR-0003).
- `ragcore/application/`: use cases (micro-batch indexing, the RAG graph). Imports domain + ports + orchestration libs like LangGraph.
- `ragcore/adapters/`: port implementations used by 2+ deployables (Qdrant, pgvector, ONNX), with their deps as optional extras.
- Each service's `main.py` is its composition root: the only place that picks and wires adapters.

Placement: code enters `ragcore` only when 2+ deployables need it; a service-only adapter (FastAPI routes, SSE) stays in its service. Small services (`outbox_relay`, `freshness_probe`, `admin`) are plain modules + `main.py`, without ports. Spark's `foreachBatch` stays a thin shell around a pure application function, so ingestion cases are unit-tested without Spark. `packages/ragcore/tests/test_layers.py` enforces the import rules; a failure there means the code belongs in an outer layer.

### Analytics SQL (BigQuery tested on DuckDB)

`analytics/sql/*.sql` is written in **BigQuery dialect**. `tests/test_analytics_sql.py` transpiles each file with `sqlglot` (`read="bigquery", write="duckdb"`) and runs it on a DuckDB fixture, so no GCP is needed in CI. New SQL files are automatically picked up by `test_every_query_transpiles_and_runs`; if you add a table they read, add it to `FIXTURES` in that test, and add a dedicated assertion test. Keep to SQL that sqlglot can transpile.

## Conventions

- `packages/ragcore` uses a src layout with `hatchling`; workspace members are `packages/*`. Each service gets its own directory under `services/` or `ingest/`.
- Tests live in `packages/<pkg>/tests/` (unit) and top-level `tests/` (cross-cutting, `tests/integration/` reserved). `pytest` `testpaths` is configured for both; tests needing optional deps use `pytest.importorskip`.
- Never commit `.env`, generated data, model weights (`*.onnx`, `*.safetensors`), `*.parquet`, `docs/results/*/`, or Terraform state (see `.gitignore`).
