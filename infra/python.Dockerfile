# One image recipe for every Python service of the workspace:
#   docker build -f infra/python.Dockerfile --build-arg PACKAGE=rag-admin .
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /usr/local/bin/uv
ENV UV_NO_CACHE=1 UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH"
WORKDIR /app
ARG PACKAGE
COPY pyproject.toml uv.lock ./
COPY packages packages
COPY services services
COPY ingest ingest
COPY kb kb
COPY eval eval
RUN uv sync --frozen --no-dev --package ${PACKAGE}
