# ---------- stage 1: build ----------
FROM python:3.14-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

ENV UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_HTTP_TIMEOUT=120

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential pkg-config libhdf5-dev libeccodes-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /project
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# ---------- stage 2: runtime ----------
FROM python:3.14-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
        libhdf5-310 libeccodes0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /project
COPY --from=builder /project/.venv /project/.venv

COPY main.py simple_simulator.py ./
COPY bidder_data/ bidder_data/

ENV PATH="/project/.venv/bin:$PATH"
CMD ["python", "main.py"]