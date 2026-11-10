# Cloud Run image for rag-api (M7, PLAN.md §7.3: < 250 MB, deleted with the registry on destroy).
#   docker build -f infra/cloudrun.Dockerfile -t rag/api:final-test .
# Two stages: the build stage has uv; the runtime stage only gets the virtualenv, the three workspace packages
# the API imports and the int8 e5 model. Cloud Run sets $PORT.
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /usr/local/bin/uv
ENV UV_NO_CACHE=1 UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages packages
COPY services services
COPY ingest ingest
COPY kb kb
COPY eval eval
RUN uv sync --frozen --no-dev --no-editable --package rag-api

FROM python:3.12-slim
ENV PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1 MODEL_DIR=/models/multilingual-e5-small
RUN useradd --system --uid 10001 app
COPY --from=build /opt/venv /opt/venv
COPY models/multilingual-e5-small/model_qint8_avx512_vnni.onnx models/multilingual-e5-small/tokenizer.json /models/multilingual-e5-small/
USER app
EXPOSE 8080
CMD ["sh", "-c", "exec uvicorn rag_api.main:build_app --factory --host 0.0.0.0 --port ${PORT:-8080}"]
