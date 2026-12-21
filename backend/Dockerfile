# SunsetTracker backend image (ticket #82): FastAPI query API.
# The container uses a uv-managed Python 3.12 environment and starts with the
# built-in mock provider unless a model endpoint is configured.
# To use a real LLM, set LLM_BASE_URL and LLM_NAME via docker compose .env or
# `docker run -e`. host.docker.internal needs the host-gateway mapping on Linux
# (docker-compose.yml includes it; docker run needs --add-host).
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim@sha256:e5b65587bce7de595f299855d7385fe7fca39b8a74baa261ba1b7147afa78e58

WORKDIR /app

# The tester uses Git to read the reference checkout or fetch it over SSH.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends git openssh-client \
    && rm -rf /var/lib/apt/lists/*

# Dependencies first so this layer is cached between source changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app/ app/
COPY shared_contracts/ shared_contracts/
COPY schemas/ schemas/
COPY code-ingestion-pipeline/config/reference-source.yaml code-ingestion-pipeline/config/reference-source.yaml
COPY code-ingestion-pipeline/config/database-rules.yaml code-ingestion-pipeline/config/database-rules.yaml
COPY code-ingestion-pipeline/config/github_known_hosts code-ingestion-pipeline/config/github_known_hosts
COPY code-ingestion-pipeline/src/migration_assistant/ code-ingestion-pipeline/src/migration_assistant/
RUN uv sync --frozen --no-dev --no-editable

ENV PATH="/app/.venv/bin:$PATH"

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER 10001

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
