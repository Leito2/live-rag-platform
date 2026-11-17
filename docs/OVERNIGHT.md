# Overnight run (2026-11-10)

## Done (all committed locally, nothing pushed)
- **M6 verified for real.** `tests/integration/test_m6_cache.py` and `test_m4_api.py` pass. `make obs-demo` ran with
  166 questions: K2 and K3 dashboards load with data, five alert rules evaluate healthy, captures in `docs/img/`.
  Cache hit rate 158/332 = 47.6 % (mock model, 6 repeated questions). README has Observability and Cost engineering.
- **M5 measured with real local models** (`qwen3:1.7b` answers, `gemma3:4b` judge): table in the README.
- **M6b**: `services/analytics_exporter` (Postgres -> Parquet via DuckDB -> BigQuery load jobs, deterministic job ids,
  watermark moves only after a successful load, question text only if `EXPORT_QUESTION_TEXT=true`), `cost_daily.sql`
  tested on DuckDB. The BigQuery client is injected: tested without GCP.
- **M7 code only**: `infra/cloudrun.Dockerfile`, `infra/gcp/main.tf` (APIs, budget alert, Artifact Registry,
  Secret Manager, two Cloud Run services at min 0 / max 2), `.github/workflows/deploy.yml` (manual), `docs/FINAL_TEST.md`,
  `QDRANT_API_KEY` support. `tests/test_infra.py` guards the cost rules.
- **M8 local**: script, preflight, retries and progress are done; no valid numbers yet (see "M8 final numbers" below).

## Failed or skipped, and why
- **Terraform**: installed afterwards with the owner's permission (v1.17.0); `terraform init -backend=false` and
  `terraform validate` pass on `infra/gcp`. Nothing was planned against a real project or applied.
- **The Cloud Run image builds** (`docker build -f infra/cloudrun.Dockerfile -t rag/api:final-test .`): 824 MB on
  disk, **226 MB compressed** (what Artifact Registry stores; limit 250 MB per image, 0.5 GB free). Not run against
  Qdrant Cloud and not pushed anywhere.
- `make obs-demo --keep` does not tear the stack down by itself: run `docker compose -p ragobs --profile obs down -v`.
- P1's containers (`realtime-fraud-detection-*`) came back by themselves when Docker Desktop started
  (`restart: unless-stopped`). They were not touched.

## M8 local rehearsal (done, 2026-11-10 evening)
n=30 stratified, Groq gpt-oss-20b via the gateway, 15.6 min, 63 calls, no errors, $0. Answerable correct 0.67,
abstention recall 1.00 / precision 0.43, false abstention 0.33, figure hallucination 0.25, retracted 0.47, TTFT
p50 1.29 s / p95 1.63 s. Numbers and analysis are in the README ("Final test, local rehearsal").
Several earlier runs were invalid: Gemma 4 on Google leaked its reasoning; two runs hit Groq's spent daily token
quota (HTTP 429 shown as 503, 45 % and 81 % errors); one died when the PC went to sleep; one (n=100) was
cancelled after 5 h. Fix: preflight, retries, progress line, n=30.
Docker cleanup ran afterwards: it also removed P1's images (no container was running); volumes untouched.

## Plan B prepared: Hugging Face Space (no card)
`infra/space/` (Dockerfile, start.sh, routes, Space README), `scripts/build_space.py` (assembles `dist/space`, 2 MB),
`scripts/index_qdrant_cloud.py` (340 articles, 660 chunks, idempotent, tested on a local Qdrant),
`scripts/final_test_remote.py` + `rag_eval.remote` (SSE client, unit-tested). The image built and ran locally
(API and gateway answered `/healthz`, 568 MB RAM). Not done: a real Space build and run (needs the owner's accounts).
Steps: `docs/FINAL_TEST.md`, section "Plan B".

## Plan C ran: local container behind a public tunnel (2026-11-17)
Hugging Face Docker Spaces are paid for free accounts (forum reports, July to September 2026) and GCP rejected the
card, so plan B is not possible at $0. `make final-test-tunnel` builds the Space image, runs it in local Docker,
exposes it with a Cloudflare quick tunnel and runs the 30 questions through the public URL; the index is the
Qdrant Cloud free cluster (loaded with `scripts/index_qdrant_cloud.py`). Result: no failed question, same quality
as the local rehearsal, TTFT p50 2.02 s / p95 2.60 s (local 1.29 / 1.63). Not a cloud host: no cold start measured.
Keys live in `.env.space` (git-ignored). The Hugging Face token is never sent to the tunnel.

## Pending for you
1. **Optional human check of the labels**: the 55 labels in `docs/results/m5/to_label.csv` were written by Claude Sonnet 5.5
   (kappa 0.24 vs the gemma3:4b judge); a second independent set by an Opus 5.5 subagent (high effort) differs in one row of 55. Both label sets are LLM labels. With the gemma3:4b judge kappa was 0.34; after fixing the judge input (citation markers) and using `gpt-oss-120b` as judge (`scripts/rejudge.py`) it is **0.79**, above 0.6. If you relabel by hand, rerun `make judge-kappa`.
2. **System settings I did not change**: `setx OLLAMA_MAX_LOADED_MODELS 1`, `.wslconfig` swap 2 GB -> 4 GB, then `wsl --shutdown`.
3. **Only if you want a real cloud host:** a GCP free-trial account (project, billing id). Plan B (Hugging Face Space) needs a paid plan; plan C already ran (see above). Revoke the Hugging Face tokens and the Qdrant Cloud key when you finish, and delete the cluster if you do not need it.
4. **Cloud Run deploy and test**: follow `docs/FINAL_TEST.md`, then repeat the question set against the Cloud Run URL
   and replace the local numbers with the cloud ones (cold and warm).
5. **CV bullets**: the memory `cv-bullets-pending` is ready to fill with the measured numbers (not stored in the repo).
