# Final test checklist

Order of preference: **AWS Free Plan** (next section, ADR-0006), then the GCP free trial, then the tunnel
test that already ran. Only the owner can create the cloud account.

# Plan A: AWS Free Plan (US$200 credits, no charge unless you upgrade)

Written and `terraform validate`d, never applied. What it deploys: one `t3.small` EC2 instance running the
same container as the tunnel test (API + gateway), built on first boot from a 2 MB bundle in a private S3
bucket; the index is Qdrant Cloud and the model is Groq's free tier. See `docs/adr/0006-aws-free-plan-for-the-final-test.md`.

## Before (once, by the owner)
1. Create the AWS account at https://aws.amazon.com/free and **choose the Free Plan**, not the Paid Plan. A card
   is requested at sign-up; check that yours is accepted. Never upgrade the account.
2. Create an IAM user (or use IAM Identity Center) with programmatic access, install the AWS CLI and run
   `aws configure`. Do not paste the keys anywhere else.
3. Fill `.env.space` (copy `.env.space.example`): `QDRANT_URL`, `QDRANT_API_KEY`, `GW_GROQ_API_KEY`.
4. In the EC2 console, check that `t3.small` is offered under your Free Plan (the list changes). If not, use
   another type of the allowed set in `infra/aws/variables.tf` (`t3.micro` has 1 GB: tight).

## Run
1. `python scripts/aws_put_secrets.py` copies the three keys to SSM Parameter Store (SecureString).
2. `python scripts/build_space.py` then `tar -czf dist/space.tgz -C dist/space .`
3. `python scripts/index_qdrant_cloud.py` if the cluster is empty (it is idempotent).
4. `cd infra/aws && terraform init && terraform apply -var allowed_cidr=<your public ip>/32`
   (add `-var alert_email=you@example.com` for the budget warning). The first boot builds the image: wait about
   10 minutes until `curl <api_url>/healthz` answers.
5. `API_URL=<api_url> python scripts/final_test_remote.py --out docs/results/m8/aws.json` (the Hugging Face token
   is never sent to a host that is not Hugging Face).
6. Cold start: `aws ec2 stop-instances --instance-ids <id>`, wait for `stopped`, `start-instances`, and run the
   script again; it times how long `/healthz` takes to answer.

## After
`terraform destroy`, then delete the three SSM parameters, revoke the IAM keys and check the Billing page shows
no charges. Copy the numbers into the README next to the local and tunnel ones.

# Plan D: GCP free trial, Cloud Run (the owner's card was not accepted)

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

# Plan C (what ran): the Space image on this machine behind a free tunnel

Plan B below stopped being free: Hugging Face now marks Docker Spaces as paid for free accounts. Plan C needs
Docker, a Qdrant Cloud free cluster and a Groq key, all in `.env.space` (git-ignored; copy `.env.space.example`):

1. `python scripts/index_qdrant_cloud.py` once (340 articles, 660 chunks; idempotent).
2. `make final-test-tunnel` builds `dist/space`, the image `rag/space:tunnel`, runs it with the three secrets
   passed by name, starts a `cloudflare/cloudflared` container for the public URL, asks the 30 questions through
   it and removes both containers. Numbers go to `docs/results/m8/tunnel.json`. `--no-build` reuses the image.
It does not measure a cloud host's cold start or CPU. The URL is random and lives only during the run.

# Plan B: Hugging Face Space (needs a paid plan for Docker today)

For when a GCP account is not possible. Same test, same question set, same numbers; only the host changes. The
Space runs the API and the gateway in one container (`infra/space/`), the index is a Qdrant Cloud free cluster,
and the model is Groq's free tier. Verified here: the image builds, both processes start and answer `/healthz`
(568 MB of RAM at rest; a free Space has 16 GB). Not verified: a real Space build, and that its CPU runs the
int8 model (if the API fails to start with an ONNX error, download `model_quint8_avx2.onnx` in the Dockerfile instead and set the Space variable `MODEL_FILE` to it).

## Before (once, by the owner)
1. Hugging Face account: https://huggingface.co/join
2. Qdrant Cloud free cluster (no card): https://cloud.qdrant.io. Note the cluster URL and create an API key.
3. A Hugging Face **write** token for the push (Settings > Access Tokens) and a **read** token for the test.
4. Space: https://huggingface.co/new-space (SDK Docker, Blank, CPU basic, **Private**). Under Settings >
   Variables and secrets add the secrets `QDRANT_URL`, `QDRANT_API_KEY` and `GW_GROQ_API_KEY` (the Groq key
   the gateway already uses). Never paste a key in a chat or a commit.
   Local copies live in `.env.space` (git-ignored, template already created): fill it in; the two scripts read it by themselves.

## Run
1. `python scripts/build_space.py` assembles `dist/space` (git-ignored, about 2 MB: no secrets, no tests).
2. Push it to the Space (the password is the write token):
   ```bash
   cd dist/space && git init -b main && git add -A && git commit -m "final test"
   git remote add space https://huggingface.co/spaces/<user>/<space>
   git push space main --force
   ```
   The Space builds the image (5 to 10 minutes, it downloads the model) and starts it.
3. Load the knowledge base into the cluster from this machine:
   `python scripts/index_qdrant_cloud.py` (reads `.env.space`; 340 articles, 660 chunks, idempotent).
4. Run the test: `python scripts/final_test_remote.py` (`SPACE_URL` and the read `HF_TOKEN` come from `.env.space`).
   For the cold start, use Settings > Factory reboot first: the script times how long `/healthz` takes to answer.
5. The numbers land in `docs/results/m8/remote.json`; copy them into the README next to the local ones.

## After
Pause or delete the Space (Settings), delete the Qdrant cluster, revoke the three tokens and the Groq key if it
was created for this test.
