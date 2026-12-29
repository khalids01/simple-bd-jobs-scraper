FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.10.10 /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    BDJOBS_CACHE_PATH=/data/db.json

WORKDIR /app

COPY pyproject.toml uv.lock* README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev || uv sync --no-dev

COPY config.json ./

EXPOSE 8010

CMD ["uv", "run", "uvicorn", "bd_job_scraper.main:app", "--host", "0.0.0.0", "--port", "8010"]
