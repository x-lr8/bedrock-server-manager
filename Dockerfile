# Build the matching frontend release with the fork's source-level patch.
FROM node:24-bookworm-slim AS frontend-builder
WORKDIR /frontend
RUN apt-get update && \
    apt-get install -y --no-install-recommends git ca-certificates && \
    rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch 1.4.0 https://github.com/DMedina559/bsm-frontend.git . && \
    test "$(git rev-parse HEAD)" = "c1c2c0b1f1d3d3760942990328a3d0ef73e0d5b0"
COPY patches/bsm-frontend-1.4.0-show-all-fields.patch /tmp/show-all-fields.patch
COPY patches/bsm-frontend-1.4.0-friends.patch /tmp/friends.patch
COPY patches/bsm-frontend-1.4.0-files.patch /tmp/files.patch
COPY patches/bsm-frontend-1.4.0-server-names.patch /tmp/server-names.patch
COPY patches/bsm-frontend-1.4.0-network-ports.patch /tmp/network-ports.patch
COPY patches/bsm-frontend-1.4.0-network-port-pools.patch /tmp/network-port-pools.patch
COPY patches/bsm-frontend-1.4.0-world-settings.patch /tmp/world-settings.patch
COPY patches/bsm-frontend-1.4.0-world-import.patch /tmp/world-import.patch
COPY patches/bsm-frontend-1.4.0-player-recovery.patch /tmp/player-recovery.patch
COPY patches/bsm-frontend-1.4.0-world-trash.patch /tmp/world-trash.patch
COPY patches/bsm-frontend-1.4.0-world-purge.patch /tmp/world-purge.patch
COPY patches/bsm-frontend-1.4.0-world-health.patch /tmp/world-health.patch
RUN git apply --check /tmp/show-all-fields.patch && \
    git apply /tmp/show-all-fields.patch && \
    git apply --check /tmp/friends.patch && \
    git apply /tmp/friends.patch && \
    git apply --check /tmp/files.patch && \
    git apply /tmp/files.patch && \
    git apply --check /tmp/server-names.patch && \
    git apply /tmp/server-names.patch && \
    git apply --check /tmp/network-ports.patch && \
    git apply /tmp/network-ports.patch && \
    git apply --check /tmp/network-port-pools.patch && \
    git apply /tmp/network-port-pools.patch && \
    git apply --check /tmp/world-settings.patch && \
    git apply /tmp/world-settings.patch && \
    git apply --check /tmp/world-import.patch && \
    git apply /tmp/world-import.patch && \
    git apply --check /tmp/player-recovery.patch && \
    git apply /tmp/player-recovery.patch && \
    git apply --check /tmp/world-trash.patch && \
    git apply /tmp/world-trash.patch && \
    git apply --check /tmp/world-purge.patch && \
    git apply /tmp/world-purge.patch && \
    git apply --check /tmp/world-health.patch && \
    git apply /tmp/world-health.patch && \
    npm ci --no-audit --no-fund && \
    npm run api:check && \
    npm run test --workspace=bsm-frontend -- tests/unit/pages/WorldHealth.test.jsx tests/unit/pages/PlayerRecovery.test.jsx tests/unit/pages/WorldImport.test.jsx tests/unit/pages/WorldSettings.test.jsx tests/unit/pages/NetworkPorts.test.jsx tests/unit/pages/ServerProperties.test.jsx tests/unit/pages/GlobalPlayers.test.jsx tests/unit/pages/AccessControl.test.jsx tests/unit/pages/FileManager.test.jsx tests/unit/pages/Overview.test.jsx tests/unit/components/Sidebar.test.jsx tests/unit/pages/ServerConfig.test.jsx tests/unit/pages/Backups.test.jsx tests/unit/pages/Monitor.test.jsx tests/unit/pages/Content.test.jsx tests/unit/pages/OnlinePlayers.test.jsx && \
    npm run build:editable

# Stage 2: Python Build
FROM python:3.14-slim AS python-builder
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src/ ./src/

RUN apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get full-upgrade -y && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

RUN pip install --upgrade pip build
ARG APP_VERSION=0.0.0
ENV SETUPTOOLS_SCM_PRETEND_VERSION=${APP_VERSION}
RUN python -m build
COPY --from=frontend-builder /frontend/python/ /frontend-python/
RUN SETUPTOOLS_SCM_PRETEND_VERSION=1.4.0 python -m build --wheel --outdir /app/dist /frontend-python

# Stage 3: Final Python Application
FROM python:3.14-slim
WORKDIR /app
# Install system dependencies and upgrade to patch vulnerabilities
# gcc supports dependencies without prebuilt wheels; database extras use pure-Python/binary drivers.
RUN apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get full-upgrade -y && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends gcc libcurl4 && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Copy built wheel from builder stage
COPY --from=python-builder /app/dist/ /app/dist/

# Install both local wheels so the patched UI is used instead of PyPI frontend.
RUN pip install --upgrade pip && \
    pip install --upgrade --force --no-cache-dir $(ls /app/dist/bedrock_server_manager-*.whl)[mysql,mariadb,postgresql] /app/dist/bsm_frontend-*.whl && \
    rm -rf /app/dist

# Bedrock-compatible recovery engine; use prebuilt wheels, never a generic LevelDB.
RUN pip install --no-cache-dir --only-binary=:all: amulet-leveldb==1.1.1 && \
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
