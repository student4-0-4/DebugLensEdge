# syntax=docker/dockerfile:1
#
# Container image of the DebugLens Edge API (debuglens-api), with the
# PostgreSQL extra. Build it from the repository root:
#
#     docker build -f apps/api/Dockerfile -t debuglens-api .
#
# docker-compose.yml runs it with PostgreSQL; see docs/docker.md. The image
# runs as an unprivileged user, holds no configuration or secrets, and keeps
# its SQLite data (when no PostgreSQL URL is set) in /var/lib/debuglens.

ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

# -- build: locked dependencies and the workspace's wheels -----------------------
FROM ${PYTHON_IMAGE} AS build

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_NO_CACHE=1
RUN pip install "uv==0.13.9"

WORKDIR /src
COPY pyproject.toml uv.lock LICENSE ./
COPY packages/python-sdk packages/python-sdk
COPY apps/api apps/api
COPY apps/mqtt-bridge apps/mqtt-bridge

# The exact versions and hashes of uv.lock; the workspace's own packages are
# built from these sources instead.
RUN uv export --frozen --no-dev --no-emit-workspace --package debuglens-api \
        --extra postgresql --format requirements-txt --output-file /requirements.txt \
    && uv build --package debuglens --wheel --out-dir /wheels \
    && uv build --package debuglens-api --wheel --out-dir /wheels

# -- runtime ------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS runtime

LABEL org.opencontainers.image.title="DebugLens Edge API" \
      org.opencontainers.image.description="Local-first IoT diagnostics and security intelligence API" \
      org.opencontainers.image.licenses="Apache-2.0"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN groupadd --system --gid 10001 debuglens \
    && useradd --system --uid 10001 --gid debuglens --home-dir /var/lib/debuglens \
        --shell /usr/sbin/nologin debuglens \
    && install --directory --owner debuglens --group debuglens --mode 0700 /var/lib/debuglens

COPY --from=build /requirements.txt /tmp/requirements.txt
COPY --from=build /wheels /tmp/wheels
RUN pip install --require-hashes --requirement /tmp/requirements.txt \
    && pip install --no-deps /tmp/wheels/*.whl \
    && rm -rf /tmp/requirements.txt /tmp/wheels

# Inside the container the API listens on all interfaces; docker-compose.yml
# publishes it on the host's loopback interface only.
ENV DEBUGLENS_API_HOST=0.0.0.0 \
    DEBUGLENS_API_PORT=8000 \
    DEBUGLENS_API_ENVIRONMENT=production \
    DEBUGLENS_API_DATA_DIR=/var/lib/debuglens

WORKDIR /var/lib/debuglens
USER debuglens:debuglens
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/ready', timeout=4).status == 200 else 1)"]

CMD ["debuglens-api"]
