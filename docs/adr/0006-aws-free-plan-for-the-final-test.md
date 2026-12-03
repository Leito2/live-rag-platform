# ADR-0006: The final test runs on the AWS Free Plan, not on GCP

- **Status:** accepted (supersedes the GCP part of ADR-0004; its $0 rule and the free-tier LLM stay)
- **Date:** 2026-11-17

## Context
ADR-0004 planned the final test on Cloud Run inside the GCP free trial. The owner's card was not accepted by GCP.
The fallback (a Hugging Face Docker Space) turned out to be paid for free accounts. A local container behind a
Cloudflare tunnel was run instead and is documented, but it is not a cloud host: it has no real cold start and
shares a laptop. Since July 2025 AWS gives new accounts a **Free Plan**: up to US$200 in credits (US$100 at
sign-up, US$100 more for using a few services), valid for 6 months, and no charge unless the owner upgrades
to the Paid Plan by hand. It needs a card to sign up, which the owner has to confirm works.

## Decision
- **Host:** one EC2 instance of a Free-Plan-eligible type (`t3.small`, 2 GB) runs the same container as the
  tunnel test (query API + gateway), built on first boot from a ~0.5 MB bundle in a private S3 bucket.
- **Index and model unchanged:** Qdrant Cloud free cluster and Groq's free tier through the gateway.
- **Secrets:** three SSM Parameter Store parameters created by hand with the AWS CLI. Terraform never sees them,
  so the state file holds no key. The instance role can read only that prefix.
- **Exposure:** the security group admits only the owner's address (`allowed_cidr` has no default), because the
  API has no login and every question spends free-tier quota. IMDSv2 only.
- **Cost rules:** no NAT gateway, load balancer, database, Kubernetes or Fargate (`tests/test_infra.py`). The
  account stays on the Free Plan (never upgrade). `terraform destroy` removes everything. Terraform is
  `validate` only here; `apply` is the owner's, with their account.
- **Cold start:** measured by `aws ec2 stop-instances`, `start-instances`, then timing `/healthz`.

## Considered options
- **Lambda container + function URL:** scales to zero, but SSE streaming from Python needs the Lambda Web
  Adapter and the cold start would measure the adapter more than the system.
- **ECS Fargate / App Runner:** bill by the second and would burn credits; not Free-Plan friendly.
- **ECR instead of an S3 bundle:** a ~450 MB image push from this laptop for no gain.

## Consequences
The README can claim a cloud run only after the owner applies this and the test passes. Until then the tunnel
test is the honest ceiling.
