# ==============================================================================
# Stage 1: Build Zero-External-CDN Offline Vue 3 + Live2D + Silero-VAD HUD
# ==============================================================================
FROM node:22-alpine AS frontend-builder

WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY frontend/ ./
RUN npm run build


# ==============================================================================
# Stage 2: TrailMate V4 FastAPI + Edge Perception + FFmpeg HUD Runtime
# ==============================================================================
FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    TZ=Asia/Shanghai \
    ENABLE_HTTPS=true \
    RUN_MODE=mock_g318

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        bzip2 \
        openssl \
        ffmpeg \
        fonts-wqy-microhei \
        libglib2.0-0 \
        libportaudio2 \
        libsndfile1 \
        tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# 1. Install locked Python dependencies + hardware inference extras (sherpa-onnx, opencv-headless, sounddevice)
COPY backend/pyproject.toml backend/uv.lock /app/backend/
RUN cd /app/backend && uv sync --frozen --no-dev --extra hardware --no-install-project

COPY agent_worker/pyproject.toml agent_worker/uv.lock /app/agent_worker/
RUN cd /app/agent_worker && uv sync --frozen --no-dev --no-install-project
COPY agent_worker/runner.py agent_worker/approval_graph.py /app/agent_worker/
COPY agent_worker/skills /app/agent_worker/skills

# 2. Copy backend (including SQLite migrations), helper scripts, and compiled offline frontend
COPY backend/app /app/backend/app
COPY scripts /app/scripts
COPY .env.example /app/.env.example
COPY docker/entrypoint.sh /app/docker/entrypoint.sh
COPY --from=frontend-builder /build/frontend/dist /app/frontend/dist

RUN sed -i 's/\r$//' /app/docker/entrypoint.sh /app/scripts/setup_local_models.sh \
    && chmod +x /app/docker/entrypoint.sh /app/scripts/setup_local_models.sh \
    && mkdir -p /app/data/certs /app/data/models /app/data/trips

EXPOSE 8000 8443
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${TRAILMATE_PORT:-${COPILOT_PORT:-8000}}/api/health" || exit 1

ENTRYPOINT ["/app/docker/entrypoint.sh"]
