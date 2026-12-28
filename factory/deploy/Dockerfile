FROM node:24-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS node

FROM node AS web
WORKDIR /web
COPY factory/web/package*.json ./
RUN npm ci --no-fund --no-audit
COPY factory/web/ .
RUN npm run build

FROM node AS harness
RUN npm install --global --ignore-scripts --no-fund --no-audit @openai/codex@0.180.0 \
    && codex --version

FROM docker:29.5.3-cli@sha256:11e1133c30f3ceb73c6bdc7dfb78b3f9ed8e8e0d1d0400e91c5ec2eb240bf2ff AS cli
FROM ghcr.io/astral-sh/uv:0.11.7@sha256:240fb85ab0f263ef12f492d8476aa3a2e4e1e333f7d67fbdd923d00a506a516a AS uv

FROM python:3.13-slim-bookworm@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7 AS base
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates procps \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/agensh/factory
ENV FACTORY_DATA=/var/lib/factory FACTORY_REPOSITORY_ROOT=/sources FACTORY_AGENSH_ROOT=/opt/agensh \
    PATH="/opt/agensh/factory/.venv/bin:${PATH}" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY factory/pyproject.toml factory/uv.lock ./
RUN --mount=from=uv,source=/uv,target=/usr/bin/uv uv sync --locked --no-dev --no-cache --no-install-project
COPY factory/src/ src/
RUN --mount=from=uv,source=/uv,target=/usr/bin/uv uv sync --locked --no-dev --no-cache
COPY skills/library/revision_gate.py /opt/agensh/skills/library/
ARG FACTORY_UID=1000
RUN test "$FACTORY_UID" -gt 0 && useradd --create-home --uid "$FACTORY_UID" --user-group factory
USER factory
ENTRYPOINT ["factory"]

FROM base AS api
COPY --from=web /web/dist /opt/agensh/factory/web/dist
CMD ["serve", "--host", "0.0.0.0"]

FROM base AS worker
COPY --from=cli /usr/local/bin/docker /usr/local/bin/
COPY --from=cli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/
COPY --from=uv /uv /usr/local/bin/
COPY --from=harness /usr/local/bin/node /usr/local/bin/
COPY --from=harness /usr/local/lib/node_modules/ /usr/local/lib/node_modules/
USER root
RUN ln -s ../lib/node_modules/@openai/codex/bin/codex.js /usr/local/bin/codex \
    && ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
COPY core/agent/ /opt/agensh/core/agent/
COPY core/scripts/affected_checks.py /opt/agensh/core/scripts/
COPY skills/ /opt/agensh/skills/
COPY tasks/software_factory/ /opt/agensh/tasks/software_factory/
USER factory
RUN mkdir -m 700 /home/factory/build-check && CODEX_HOME=/home/factory/build-check codex --version && rm -rf /home/factory/build-check \
    && docker compose version && factory --help > /dev/null
CMD ["worker"]
