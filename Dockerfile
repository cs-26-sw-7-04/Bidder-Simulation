FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

WORKDIR /project

# 1. dependencies first (cached unless these files change)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# 2. then your code
COPY src/ src/

ENV PATH="/project/.venv/bin:$PATH" \
    PYTHONPATH=/project/src

CMD ["python", "-m", "main.py"]