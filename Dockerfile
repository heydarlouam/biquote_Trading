# Build the browser terminal once; serve it from the same origin as the API.
FROM node:22-alpine AS web-build
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
ARG VITE_API_BASE_URL=
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}
RUN npm run build

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TRADING_HOST=0.0.0.0 \
    TRADING_PORT=8000 \
    TRADING_DATABASE_PATH=/app/data/trading.sqlite3 \
    TRADING_WEB_DIST=/app/web/dist

WORKDIR /app

# gosu lets the entrypoint initialize the mounted persistent-volume ownership
# as root, then run the actual trading service as the unprivileged app user.
RUN apt-get update \
    && apt-get install -y --no-install-recommends gosu \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --create-home app \
    && mkdir -p /app/data /app/web \
    && chown -R app:app /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN python -m pip install --upgrade pip \
    && python -m pip install ".[market-data,api]"

COPY --from=web-build /web/dist /app/web/dist
COPY docker/entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN chmod 0755 /usr/local/bin/docker-entrypoint.sh

EXPOSE 8000
VOLUME ["/app/data"]

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["biquote-trading"]
