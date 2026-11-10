# Spark ingest image (Debian 12 so openjdk-17 exists): Python 3.12 + Java 17 + pyspark 3.5.4 + the Kafka connector JARs baked in.
# Build from the repository root: docker build -f ingest/spark/Dockerfile .
FROM python:3.12-slim-bookworm
RUN apt-get update \
 && apt-get install -y --no-install-recommends openjdk-17-jre-headless curl procps \
 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /usr/local/bin/uv

# Kafka connector for Spark 3.5.x / Scala 2.12, downloaded at build time (no runtime Maven access).
RUN mkdir /jars && cd /jars \
 && M=https://repo1.maven.org/maven2 \
 && curl -fsSLO $M/org/apache/spark/spark-sql-kafka-0-10_2.12/3.5.4/spark-sql-kafka-0-10_2.12-3.5.4.jar \
 && curl -fsSLO $M/org/apache/spark/spark-token-provider-kafka-0-10_2.12/3.5.4/spark-token-provider-kafka-0-10_2.12-3.5.4.jar \
 && curl -fsSLO $M/org/apache/kafka/kafka-clients/3.4.1/kafka-clients-3.4.1.jar \
 && curl -fsSLO $M/org/apache/commons/commons-pool2/2.11.1/commons-pool2-2.11.1.jar

ENV UV_NO_CACHE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH" \
    JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64 PYSPARK_PYTHON=/opt/venv/bin/python
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages packages
COPY services services
COPY ingest ingest
COPY kb kb
COPY eval eval
RUN uv sync --frozen --no-dev --package rag-ingest --extra spark
CMD ["python", "-m", "rag_ingest.job"]
