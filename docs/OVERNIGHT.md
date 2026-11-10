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
- **M8 local**: see the README ("Final test, local rehearsal") and the section below.

## Failed or skipped, and why
- **Terraform**: installed afterwards with the owner's permission (v1.17.0); `terraform init -backend=false` and
  `terraform validate` pass on `infra/gcp`. Nothing was planned against a real project or applied.
- **The Cloud Run image builds** (`docker build -f infra/cloudrun.Dockerfile -t rag/api:final-test .`): 824 MB on
  disk, **226 MB compressed** (what Artifact Registry stores; limit 250 MB per image, 0.5 GB free). Not run against
  Qdrant Cloud and not pushed anywhere.
- **First M8 attempt was invalid**: 85 % of calls returned 503 because both free-tier quotas ran out (the run had no
  pause). Fixed with `--pause` between questions and Google first in the chain; the numbers reported are from the rerun.
- `make obs-demo --keep` does not tear the stack down by itself: run `docker compose -p ragobs --profile obs down -v`.
- P1's containers (`realtime-fraud-detection-*`) came back by themselves when Docker Desktop started
  (`restart: unless-stopped`). They were not touched.

## M8 final numbers: pending (cancelled on purpose)
Four local runs gave no valid numbers: Gemma 4 on Google leaked its reasoning, two runs lost calls to Groq's
spent daily token quota (HTTP 429 shown by the gateway as 503, 45 % and 81 % errors) and one died when the PC
went to sleep. A fifth run (n=100, retries) was cancelled after 5 h. `make final-test-local` now defaults to
n=30 (stratified: 12 simple, 6 paraphrase, 6 multi-hop, 6 no-answer), 30 s pause, 2 retries, a preflight that
aborts if the quota is spent, and one progress line per question. Run it once on a day the Groq quota is fresh.

## Pending for you
1. **Optional human check of the labels**: the 55 labels in `docs/results/m5/to_label.csv` were written by Claude Sonnet 5.5
   (kappa 0.24 vs the gemma3:4b judge, below 0.6). If you relabel by hand, rerun `make judge-kappa`.
2. **System settings I did not change**: `setx OLLAMA_MAX_LOADED_MODELS 1`, `.wslconfig` swap 2 GB -> 4 GB, then `wsl --shutdown`.
3. **GCP free-trial account**, a project, the billing account id, and a Qdrant Cloud free cluster.
4. **Cloud Run deploy and test**: follow `docs/FINAL_TEST.md`, then repeat the question set against the Cloud Run URL
   and replace the local numbers with the cloud ones (cold and warm).
5. **CV bullets**: the memory `cv-bullets-pending` is ready to fill with the measured numbers (not stored in the repo).
