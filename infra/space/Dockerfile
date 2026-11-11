# Hugging Face Space (Docker SDK, free CPU basic: 2 vCPU, 16 GB): the rag API and the llm-gateway in ONE container.
# Plan B of the final test when no GCP account is possible (docs/FINAL_TEST.md). Built by scripts/build_space.py,
# which puts this file at the root of the Space repository next to the code it copies.
# Secrets (Space settings, never in the repository): QDRANT_URL, QDRANT_API_KEY, GW_GROQ_API_KEY.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /usr/local/bin/uv
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_NO_CACHE=1 PYTHONUNBUFFERED=1
WORKDIR /home/user/app

# The query API (its own virtualenv: the gateway pins other versions).
COPY --chown=user pyproject.toml uv.lock ./
COPY --chown=user packages packages
COPY --chown=user services services
COPY --chown=user ingest ingest
COPY --chown=user kb kb
COPY --chown=user eval eval
RUN UV_PROJECT_ENVIRONMENT=/home/user/venv-api uv sync --frozen --no-dev --no-editable --package rag-api

# The gateway, from the sibling repository (copied into ./gateway by the build script).
COPY --chown=user gateway gateway
RUN cd gateway && UV_PROJECT_ENVIRONMENT=/home/user/venv-gw uv sync --frozen --no-dev

# The int8 e5 model (118 MB) is downloaded at build time instead of living in the repository.
RUN mkdir -p models/multilingual-e5-small \
    && curl -fsSL -o models/multilingual-e5-small/model_qint8_avx512_vnni.onnx \
       https://huggingface.co/intfloat/multilingual-e5-small/resolve/main/onnx/model_qint8_avx512_vnni.onnx \
    && curl -fsSL -o models/multilingual-e5-small/tokenizer.json \
       https://huggingface.co/intfloat/multilingual-e5-small/resolve/main/onnx/tokenizer.json

COPY --chown=user routes.yaml start.sh ./
ENV MODEL_DIR=/home/user/app/models/multilingual-e5-small
EXPOSE 7860
CMD ["bash", "start.sh"]
