# syntax=docker/dockerfile:1

# Build the tested immutable frontend revision from the separate fork.
FROM node:24-bookworm-slim AS frontend-builder
WORKDIR /frontend
# DEV supplies a UTC day so security/package refreshes are not cached indefinitely.
ARG BSM_SECURITY_REFRESH=local
RUN apt-get update && \
    apt-get install -y --no-install-recommends git ca-certificates && \
    rm -rf /var/lib/apt/lists/*
COPY frontend-revision.txt /tmp/frontend-revision.txt
RUN set -eu; \
    revision="$(cat /tmp/frontend-revision.txt)"; \
    printf '%s\n' "$revision" | grep -Eq '^[0-9a-f]{40}$'; \
    git init .; \
    git remote add origin https://github.com/x-lr8/bsm-frontend.git; \
    git fetch --depth 1 origin "$revision"; \
    git checkout --detach FETCH_HEAD; \
    test "$(git rev-parse HEAD)" = "$revision"
RUN --mount=type=cache,target=/root/.npm,sharing=locked npm ci --no-audit --no-fund
RUN npm run api:check && \
    npm run test --workspace=bsm-frontend -- tests/unit/pages/ServerOperationHealth.test.jsx tests/unit/pages/WorldHealth.test.jsx tests/unit/pages/PlayerRecovery.test.jsx tests/unit/pages/WorldImport.test.jsx tests/unit/pages/WorldSettings.test.jsx tests/unit/pages/NetworkPorts.test.jsx tests/unit/pages/ServerProperties.test.jsx tests/unit/pages/GlobalPlayers.test.jsx tests/unit/pages/AccessControl.test.jsx tests/unit/pages/FileManager.test.jsx tests/unit/pages/Overview.test.jsx tests/unit/components/Sidebar.test.jsx tests/unit/pages/ServerConfig.test.jsx tests/unit/pages/Backups.test.jsx tests/unit/pages/Monitor.test.jsx tests/unit/pages/Content.test.jsx tests/unit/pages/OnlinePlayers.test.jsx tests/unit/pages/PluginSettings.test.jsx tests/unit/pages/DynamicPage.test.jsx && \
    npm run build:editable

# Stage 2: Python Build
FROM python:3.14-slim AS python-builder
WORKDIR /app
ARG BSM_SECURITY_REFRESH=local
RUN apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get full-upgrade -y && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

RUN --mount=type=cache,target=/root/.cache/pip,sharing=locked pip install --upgrade pip build
# Build the independent, pinned frontend wheel before copying backend sources.
COPY --from=frontend-builder /frontend/python/ /frontend-python/
RUN --mount=type=cache,target=/root/.cache/pip,sharing=locked SETUPTOOLS_SCM_PRETEND_VERSION=1.4.0 python -m build --wheel --outdir /app/dist /frontend-python
COPY pyproject.toml README.md LICENSE ./
COPY src/ ./src/
ARG APP_VERSION=0.0.0
ENV SETUPTOOLS_SCM_PRETEND_VERSION=${APP_VERSION}
RUN --mount=type=cache,target=/root/.cache/pip,sharing=locked python -m build

# Stage 3: Final Python Application
FROM python:3.14-slim
WORKDIR /app
# Install system dependencies and upgrade to patch vulnerabilities
# gcc supports dependencies without prebuilt wheels; database extras use pure-Python/binary drivers.
ARG BSM_SECURITY_REFRESH=local
RUN apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get full-upgrade -y && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends gcc libcurl4 && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Copy built wheel from builder stage
COPY --from=python-builder /app/dist/ /app/dist/

# Install both local wheels so the paired fork UI is used instead of PyPI frontend.
RUN --mount=type=cache,target=/root/.cache/pip,sharing=locked pip install --upgrade pip && \
    pip install --upgrade --force $(ls /app/dist/bedrock_server_manager-*.whl)[mysql,mariadb,postgresql] /app/dist/bsm_frontend-*.whl && \
    rm -rf /app/dist

# Fail the image build on a backend/frontend API contract mismatch.
COPY frontend-revision.txt /app/frontend-revision.txt
COPY --from=frontend-builder /frontend/packages/api-client/src/generated/openapi.json /tmp/frontend-openapi.json
RUN python -c 'from bedrock_server_manager.web.contract import main; main()' --check /tmp/frontend-openapi.json && \
    rm /tmp/frontend-openapi.json

# Bedrock-compatible recovery engine; use prebuilt wheels, never a generic LevelDB.
RUN --mount=type=cache,target=/root/.cache/pip,sharing=locked pip install --only-binary=:all: amulet-leveldb==1.1.1 && \
    python -c "from leveldb import LevelDB, CompressionType; assert CompressionType.ZlibRawCompression"

# Set default environment variables
ENV HOST=0.0.0.0
ENV PORT=11325

# Expose ports
EXPOSE 11325
EXPOSE 19132/tcp
EXPOSE 19132/udp
EXPOSE 19133/udp

# Copy entrypoint script
COPY docker-entrypoint.sh /docker-entrypoint.sh
RUN chmod +x /docker-entrypoint.sh

# Entrypoint and Command to run the application
ENTRYPOINT ["/docker-entrypoint.sh"]
CMD ["start"]
