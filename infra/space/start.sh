#!/usr/bin/env bash
# Starts the gateway on localhost:8088, then the query API on :7860 (the port a Space exposes).
# The key the API uses to call the gateway is generated here at every start: nothing secret is stored.
set -euo pipefail

KEY="gw_rag-api_$(python3 -c 'import secrets; print(secrets.token_hex(16))')"
HASH="$(printf %s "$KEY" | sha256sum | cut -d' ' -f1)"
mkdir -p /tmp/gw
cat > /tmp/gw/clients.yaml <<EOF
clients:
  rag-api: { key_sha256: "$HASH", rpm: 600, budget_usd_per_day: 0, allowed_aliases: [fast] }
EOF
cp routes.yaml /tmp/gw/routes.yaml

export GW_ENV=prod GW_CLIENTS_FILE=/tmp/gw/clients.yaml GW_ROUTES_FILE=/tmp/gw/routes.yaml
export GW_CACHE_BACKEND=off GW_EMBEDDER=off GW_GUARDRAILS_MODE=off GW_ACCESS_LOG=false
export GW_RATE_LIMIT_BACKEND=memory GW_BUDGET_BACKEND=memory GW_RUN_BUDGET_USD=0

(cd gateway && exec /home/user/venv-gw/bin/python -m uvicorn llm_gateway.main:app \
    --host 127.0.0.1 --port 8088) &

for _ in $(seq 1 60); do
  curl -fs http://127.0.0.1:8088/healthz > /dev/null && break
  sleep 1
done

export GATEWAY_URL=http://127.0.0.1:8088 GATEWAY_API_KEY="$KEY" GATEWAY_ALIAS=fast
exec /home/user/venv-api/bin/uvicorn rag_api.main:build_app --factory --host 0.0.0.0 --port 7860
