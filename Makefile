.DEFAULT_GOAL := help
PROFILE ?= full-lite
.PHONY: obs-demo eval-full judge-kappa api ttft-demo eval-retrieval help doctor setup up down test test-integration freshness-demo lint fmt tf-plan kb-seed reindex eval eval-full eval-final gcp-final-test

help:      ## List targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-15s %s\n", $$1, $$2}'
doctor:    ## Check prerequisites
	python scripts/doctor.py
setup:     ## Install Python dependencies (uv workspace)
	uv sync --all-packages --dev
up:        ## Start a profile: make up PROFILE=ingest|serve|full-lite
	docker compose --profile $(PROFILE) up -d
down:      ## Stop everything
	docker compose --profile ingest --profile serve --profile full-lite down
test:      ## Unit tests
	uv run pytest -q
test-integration:   ## M1 integration test (Docker; own ports, coexists with other stacks)
	uv run pytest -m integration -q -o addopts="" tests/integration
kb-seed:   ## Generate the KB from kb/product_sheet.yaml and PUT it through the Admin API
	uv run python -m kbgen.seed --url $${ADMIN_URL:-http://localhost:8000}
reindex:   ## Blue/green re-index: build kb_v{n+1} from `articles`, swap the kb_live alias
	DATABASE_URL=$${DATABASE_URL:-postgresql://rag:rag@localhost:5432/rag} QDRANT_URL=$${QDRANT_URL:-http://localhost:6333} uv run python -m rag_ingest.reindex
freshness-demo:   ## Measure freshness: 20 probes against the running stack, prints p50/p95
	uv run python -m rag_freshness.main --n 20 --every 3 --out docs/results/m2/freshness.json
api:       ## Run the query API locally on :8001 (needs Qdrant, the model and a gateway; see README)
	uv run uvicorn rag_api.main:build_app --factory --port 8001
ttft-demo:   ## M4: question -> SSE over the real stack (Qdrant + e5 + llm-gateway mock), prints TTFT p50/p95
	uv run pytest -m integration -o addopts="" -s tests/integration/test_m4_api.py
eval-retrieval:   ## Qdrant vs pgvector, dense/keyword/hybrid, real e5 model (Docker; own ports)
	uv run pytest -m integration -o addopts="" -s tests/integration/test_m3_compare.py
eval-full:   ## M5: basic vs agent vs ablations on the real stack (Qdrant + model + gateway); see eval/src/rag_eval/full.py
	uv run python scripts/eval_full_stack.py --n 60 --seed 7 --judge --label-sheet
obs-demo:   ## M6: dashboards K2/K3 with real traffic on 8 GB (API + Qdrant + Prometheus + Grafana, mock model); --keep for screenshots
	uv run python scripts/obs_demo.py --minutes 3
judge-kappa:   ## M5: Cohen's kappa between your labels (to_label.csv) and the judge (judged.json)
	uv run python -m rag_eval.judge kappa docs/results/m5/to_label.csv docs/results/m5/judged.json
eval:      ## Retrieval gate (CI): lexical Recall@5 must not fall >2 points; no services needed
	uv run python -m rag_eval.gate
lint:      ## Lint
	uv run ruff check .
fmt:       ## Format
	uv run ruff format .
tf-plan:   ## Terraform plan only (never apply outside the final test)
	cd infra/gcp && terraform init -backend=false && terraform validate
eval-final gcp-final-test:   ## Later milestones (PLAN.md §12)
	@echo "'$@' arrives in a later milestone — see PLAN.md §12"; exit 1
