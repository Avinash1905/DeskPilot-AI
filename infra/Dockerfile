# Multi-stage Dockerfile for DeskPilot-AI API
FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build
COPY pyproject.toml README.md* ./
COPY src ./src

RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install ".[api]" || /opt/venv/bin/pip install fastapi uvicorn pydantic httpx

FROM python:3.12-slim AS runtime

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DESKPILOT_HOST="0.0.0.0" \
    DESKPILOT_PORT="8000"

RUN groupadd --system deskpilot \
    && useradd --system --gid deskpilot --create-home deskpilot

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY src ./src

RUN mkdir -p /app/workspace && chown -R deskpilot:deskpilot /app
USER deskpilot

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"

CMD ["uvicorn", "deskpilot.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
