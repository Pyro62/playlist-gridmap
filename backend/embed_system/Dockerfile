# syntax=docker/dockerfile:1
# Embed worker image. Build from the REPO ROOT (pyproject.toml/uv.lock live there):
#   docker build -f backend/embed_system/Dockerfile -t playlist-worker .
# Run locally:
#   docker run --rm --env-file backend/.env playlist-worker
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.12.12 /uv /usr/local/bin/uv

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    HF_HOME=/opt/hf

# non-root user; owns the HF cache so transformers can take its file locks at runtime
RUN useradd --create-home worker && mkdir -p /opt/hf && chown worker /opt/hf

WORKDIR /app

# 1) dependencies: cached layer, only rebuilt when the lockfile changes
COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra worker --no-install-project

# 2) roberta-base: CLAP_Module() loads it from HuggingFace at init; bake it in so startup never hits the network
USER worker
RUN python -c "from transformers import RobertaTokenizer, RobertaModel; \
RobertaTokenizer.from_pretrained('roberta-base'); RobertaModel.from_pretrained('roberta-base')"
ENV HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1
USER root

# 3) CLAP checkpoint (2.2 GB): its own layer BEFORE the code, so code changes don't re-upload it
COPY backend/music_audioset_epoch_15_esc_90.14.pt /models/clap.pt
ENV CLAP_CHECKPOINT=/models/clap.pt

# 4) code: only what the worker imports (no API routes, no projection)
COPY backend/config.py backend/database.py backend/models.py backend/sqs.py backend/ 
COPY backend/embed_system/ backend/embed_system/

USER worker
WORKDIR /app/backend
# exec form: python is PID 1 and receives SIGTERM directly (Spot interruption -> release_claims)
CMD ["python", "-m", "embed_system.worker"]
