# syntax=docker/dockerfile:1
#
# Container image of the DebugLens Edge dashboard: the production build,
# served by an unprivileged nginx that forwards /api/ to the API. Build it
# from the repository root:
#
#     docker build -f apps/dashboard/Dockerfile -t debuglens-dashboard .
#
# The dashboard calls the API on its own origin (/api/...), so no CORS
# configuration is needed; docker-compose.yml names the API service "api".

ARG NODE_IMAGE=node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb
ARG NGINX_IMAGE=nginxinc/nginx-unprivileged:1.30-alpine@sha256:f5116ed4606f3eb015dd4a8e28cb9b351476dc0ad4bc6e9f93b19cec130cdf03

# -- build ----------------------------------------------------------------------------
FROM ${NODE_IMAGE} AS build

ENV CI=true
RUN npm install --global "pnpm@12.23.0"

WORKDIR /src
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY apps/dashboard/package.json apps/dashboard/package.json
RUN pnpm install --frozen-lockfile

COPY apps/dashboard apps/dashboard
RUN pnpm --filter @debuglens/dashboard build

# -- runtime -------------------------------------------------------------------------------
FROM ${NGINX_IMAGE} AS runtime

LABEL org.opencontainers.image.title="DebugLens Edge dashboard" \
      org.opencontainers.image.description="Web dashboard of DebugLens Edge, served by nginx" \
      org.opencontainers.image.licenses="Apache-2.0"

COPY apps/dashboard/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /src/apps/dashboard/dist /usr/share/nginx/html

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["wget", "--quiet", "--spider", "http://127.0.0.1:8080/"]
