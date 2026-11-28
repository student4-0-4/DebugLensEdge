# syntax=docker/dockerfile:1
#
# Container image of the DebugLens Edge MQTT bridge (debuglens-mqtt-bridge).
# Build it from the repository root:
#
#     docker build -f apps/mqtt-bridge/Dockerfile -t debuglens-mqtt-bridge .
#
# docker-compose.yml runs it in the "mqtt" profile; see docs/docker.md. The
# device tokens come from a file mounted at run time, never from the image.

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

RUN uv export --frozen --no-dev --no-emit-workspace --package debuglens-mqtt-bridge \
        --format requirements-txt --output-file /requirements.txt \
    && uv build --package debuglens --wheel --out-dir /wheels \
    && uv build --package debuglens-mqtt-bridge --wheel --out-dir /wheels

# -- runtime ------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS runtime

LABEL org.opencontainers.image.title="DebugLens Edge MQTT bridge" \
      org.opencontainers.image.description="Forwards DebugLens events from an MQTT broker to the API" \
      org.opencontainers.image.licenses="Apache-2.0"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN groupadd --system --gid 10001 debuglens \
    && useradd --system --uid 10001 --gid debuglens --no-create-home \
        --shell /usr/sbin/nologin debuglens

COPY --from=build /requirements.txt /tmp/requirements.txt
COPY --from=build /wheels /tmp/wheels
RUN pip install --require-hashes --requirement /tmp/requirements.txt \
    && pip install --no-deps /tmp/wheels/*.whl \
    && rm -rf /tmp/requirements.txt /tmp/wheels

USER debuglens:debuglens

CMD ["debuglens-mqtt-bridge"]
