FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TRADING_HOST=0.0.0.0 \
    TRADING_PORT=8000 \
    TRADING_DATABASE_PATH=/app/data/trading.sqlite3

WORKDIR /app

RUN useradd --system --uid 10001 --create-home app \
    && mkdir -p /app/data \
    && chown -R app:app /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN python -m pip install --upgrade pip \
    && python -m pip install ".[market-data,api]"

USER app

EXPOSE 8000
VOLUME ["/app/data"]

CMD ["biquote-trading"]
