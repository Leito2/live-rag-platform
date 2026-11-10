# Final test checklist (Cloud Run, free trial, $0)

Nothing here has been executed yet: it needs a Google Cloud free-trial account that only the owner can create.
The same test already runs locally through the gateway (see `docs/results/m8/`).

## Before (once)
1. Create the GCP free-trial account and a project; note the billing account id.
2. Create a Qdrant Cloud free cluster; note its URL and API key. Check the current free-tier terms.
3. Create a service account for the deploy, add its JSON key to the GitHub secret `GCP_SA_KEY`.
4. Add the rest of the repository secrets listed at the top of `.github/workflows/deploy.yml`
   (`GROQ_API_KEY` and `GOOGLE_API_KEY` come from the llm-gateway `.env`; never the Anthropic key).
5. Check that the free-tier limits of Cloud Run, Artifact Registry and the LLM provider have not changed.

## Run
1. `make tf-plan` (init without backend + validate) must be clean.
2. Build and push the two images (`infra/cloudrun.Dockerfile` for rag-api, the gateway's own Dockerfile).
   Each image must be under 250 MB: `docker images`.
3. Run the `deploy-final-test` workflow with `apply`. The budget alert is created before any service.
4. Load the knowledge base into Qdrant Cloud: `make reindex` with `QDRANT_URL` / `QDRANT_API_KEY` pointing at it.
5. Run the question set against the `api_url` output (cold start first, then warm), low concurrency.
6. Copy the numbers into `docs/results/m8/` and the README. Numbers only, never answer text.

## After
1. Run the workflow with `destroy`. The BigQuery dataset stays (no cost at rest).
2. Screenshot the GCP console with no active resources, and the billing page showing $0.
