# Build stage
FROM python:3.14-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --no-dev --frozen

# Runtime stage
FROM python:3.14-slim AS runtime
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY main.py simulator.py ./
COPY data/processed ./data/processed

RUN useradd --create-home --uid 10001 bidder
USER 10001
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1

ENTRYPOINT ["python", "main.py"]
CMD ["simple"]