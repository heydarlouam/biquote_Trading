# Service Runbook

## 1. Install

Use Python 3.12 or newer:

    python -m venv .venv
    source .venv/bin/activate
    python -m pip install -U pip
    python -m pip install -e ".[market-data,api]"

Copy the template and generate independent secrets:

    cp .env.example .env

Set:
- `TRADING_ADMIN_KEY`: random secret, at least 24 characters.
- `ACCOUNT_KEY_PEPPER`: separate random secret, at least 32 characters.
- `BIQUOTE_SYMBOLS`: exact tradeable symbols to load.
- `BIQUOTE_BASE_URL`: Biquote REST base URL used for both instrument metadata and history backfill.
- `BIQUOTE_HTTP_TIMEOUT_SECONDS`: request timeout for instrument metadata and reconnect history.
- `BIQUOTE_HISTORY_RETRY_ATTEMPTS`: attempts per recovery cycle for a failed symbol (default 3).
- `BIQUOTE_HISTORY_RETRY_SECONDS` and `BIQUOTE_HISTORY_RETRY_MAX_SECONDS`: initial and capped delay for retrying failed history backfills (defaults 5 and 60 seconds).
- `BIQUOTE_CONNECT_RETRY_SECONDS`: delay between retries when the initial SignalR connection attempt fails (default 5 seconds).
- `BIQUOTE_CATALOGUE_RETRY_SECONDS` and `BIQUOTE_CATALOGUE_MAX_RETRY_SECONDS`: initial and capped exponential retry delay for instrument metadata refresh (defaults 5 and 60 seconds).
- `QUOTE_STALE_AFTER_SECONDS`: live quote freshness limit.
- `BIQUOTE_HISTORY_MAX_AGE_SECONDS`: maximum age accepted from REST history backfill (default 300 seconds); this does not relax the live quote freshness limit.
- `BIQUOTE_FX_SYMBOLS`: actual additional symbols needed to convert non-USD profit currencies to USD. Direct, inverse and triangulated paths are supported. A tradeable symbol can itself supply an FX edge.
- `TRADING_CORS_ORIGINS`: exact browser origins, comma-separated, without paths or trailing slashes. Leave empty to disable cross-origin browser API access and reject all browser-origin WebSocket connections; browser clients need their exact origin allowlisted even when the terminal is same-origin.
- `TRADING_RATE_LIMIT_REQUESTS`, `TRADING_ADMIN_RATE_LIMIT_REQUESTS` and `TRADING_RATE_LIMIT_WINDOW_SECONDS`: per-source-IP limits for private API and admin requests (defaults 300, 60 and 60 seconds).
- `TRADING_BACKUP_INTERVAL_SECONDS`, `TRADING_BACKUP_KEEP_LAST`, `TRADING_BACKUP_RETENTION_DAYS` and optional `TRADING_BACKUP_DIR`: automatic verified SQLite backup schedule and retention (defaults 24 hours, 14 copies and 30 days).

Do not commit `.env`, the SQLite database, account keys, admin keys or peppers. Do not use wildcard CORS origins; browser WebSocket Origin headers are checked against the same allowlist.

`TRADING_LOG_LEVEL` controls application diagnostics (`DEBUG`, `INFO`, `WARNING`, `ERROR`); use `INFO` normally and temporarily set `DEBUG` when investigating feed behavior. The built-in `python -m biquote_trading` entry point emits timestamped logs to stdout/stderr, so they appear in the terminal and `docker compose logs -f trading`.

## 2. Start and stop

Start:

    python -m biquote_trading

Or:

    biquote-trading

Or:

    uvicorn biquote_trading.asgi:app --env-file .env --host 127.0.0.1 --port 8000 --workers 1 --no-access-log --no-proxy-headers

The service factory opens the SQLite registry, creates the account-aware FastAPI app with an explicit browser-origin allowlist, and starts the shared SignalR runtime during ASGI startup. The initial SignalR connection is attempted immediately; if Biquote is unavailable, the API process remains alive and retries the connection in the background. Instrument metadata is also fetched asynchronously with bounded exponential retry. Shutdown stops the retry worker/feed and closes SQLite. Uvicorn proxy-header rewriting is disabled by the built-in entry point so the application can validate the immediate TCP peer against `TRADING_TRUSTED_PROXY_CIDRS` before accepting `X-Forwarded-For`. When invoking Uvicorn directly, always pass `--no-proxy-headers`; otherwise Uvicorn may rewrite the peer address before the application trust check.

The service intentionally uses one worker. Do not increase Uvicorn workers or run multiple service instances: the in-memory account engines, quote store and event fanout are process-local.

## 3. Startup validation

The process fails fast only for local configuration or durable-storage errors:
- either secret is missing or too short;
- no tradeable symbols are configured;
- leverage is outside 1–1000;
- an invalid hub/base URL or retry configuration is supplied;
- the database cannot be opened.

External Biquote availability is not a process-startup requirement. If instrument metadata cannot be fetched, is invalid, or is incomplete, the catalogue remains unavailable and refresh retries continue. If SignalR cannot connect, the API remains live while connection retries continue. In either case, `/health` can return 200 while `/ready` returns 503; authenticated trading remains fail-closed until all configured instrument metadata, confirmed subscriptions and fresh quotes are available.

No contract size, digits, volume range, volume step or FX symbol is guessed.

## 4. Account administration

Create an account:

    curl -X POST http://127.0.0.1:8000/accounts \
      -H "X-Admin-Key: $TRADING_ADMIN_KEY" \
      -H "Content-Type: application/json" \
      -d '{"balance":"10000","leverage":100}'

The response contains a one-time `accountKey`. Store it securely and send it as `X-API-Key` or the Biquote-compatible `X-Demo-Key` header for that account. The server stores only an HMAC hash.

Admin key rotation:

    curl -X POST http://127.0.0.1:8000/accounts/ACCOUNT_ID/rotate-key \
      -H "X-Admin-Key: $TRADING_ADMIN_KEY"

Admin account deletion:

    curl -X DELETE http://127.0.0.1:8000/accounts/ACCOUNT_ID \
      -H "X-Admin-Key: $TRADING_ADMIN_KEY"

The registry enforces 20 account creations per source IP per UTC day and expires accounts after 30 days without authenticated use. It periodically sweeps expired accounts. The API also applies in-process per-source-IP request limits to private routes (default 300 requests per 60 seconds) and a stricter admin limit (default 60 per 60 seconds). These counters reset on restart and are intended for the documented single-worker deployment; use an upstream gateway/WAF for distributed limits.

Successful account creation, balance changes, reactivation, key rotation and revocation are written to the durable `admin_audit_events` table. Failed admin authentication attempts are recorded without storing supplied credentials. Read the newest audit records with:

    curl -H "X-Admin-Key: $TRADING_ADMIN_KEY" "http://127.0.0.1:8000/admin/audit?limit=100"

Audit records include action, account ID, source IP, outcome and safe operation details; raw API keys and admin keys are never stored.

## 5. Runtime behavior

- SignalR Subscribe/Unsubscribe uses one string-array argument.
- On reconnect, the runtime fetches up to 1,000 ticks from the official per-symbol history endpoint, filters to the configured history age and replays oldest-first. Failed symbols are retried with bounded exponential backoff; after each retry cycle they remain visible as pending and retry continues until recovery or service shutdown.
- Every accepted tick is fanned out to all active account engines.
- Currency/asset pair ticks refresh the shared FXRateBook.
- Pending fills, SL/TP, margin checks, margin call and stop-out are evaluated locally.
- The WebSocket endpoint `/api/demo/ws/events?after=SEQUENCE` replays account events and sends account valuation updates once per second.
- Browser clients first call `POST /api/demo/ws/ticket` with `X-Demo-Key`, then connect with the returned one-time ticket as `/api/demo/ws/events?ticket=...`. Tickets expire after 30 seconds, are single-use, and do not expose the account key in the WebSocket URL. Non-browser clients may authenticate directly with `X-API-Key` or `X-Demo-Key` headers.
- Native clients may authenticate the socket with `X-API-Key` or `X-Demo-Key`. Browser clients first POST `/ws/ticket` with the account key, then connect to `/ws/events?ticket=...`; the ticket is single-use and expires after 30 seconds.
- Redact WebSocket query strings from reverse-proxy access logs because they may contain the short-lived ticket.

## 6. Health and verification

    curl http://127.0.0.1:8000/health
    curl -i http://127.0.0.1:8000/ready

`/health` is a liveness check. `/ready` returns HTTP 503 until the SignalR transport is connected, every configured symbol subscription is confirmed, all configured trade-symbol metadata is installed and every configured open/unknown-market feed symbol has a fresh quote; explicitly closed markets may use a stored last-known quote for valuation. It returns HTTP 200 only when the required trading data path is ready. The response includes `history_backfill.pending_symbols` and per-symbol attempt/error state for diagnostics. A history API timeout alone does not block readiness when live subscriptions and fresh quotes are healthy; live quote freshness remains the trading-safety gate.

Feed diagnostics include SignalR connect/reconnect/disconnect and transport errors, initial connection retry attempts, subscription-send failures, initial connection exceptions, per-symbol history-backfill failures and accepted replay counts, per-account quote-processing exceptions, catalogue refresh exceptions, and SQLite snapshot/event persistence failures. A disconnect warning includes the transport callback details when the SignalR library supplies them; a subsequent successful connection is logged as a new session.

Run deterministic tests:

    PYTHONPATH=src python -m unittest discover -s tests -p "test_*.py" -v

Credentialed Biquote REST smoke tests are skipped unless `BIQUOTE_DEMO_KEY` is configured. For the manual REST GitHub Actions workflow, configure `BIQUOTE_DEMO_KEY` under repository Actions secrets; the workflow deliberately accepts no credential as a dispatch input. For a public-hub handshake/tick check, manually run `Live Biquote SignalR smoke` and select a supported symbol; it waits up to 60 seconds and requires no account key. Live raw payload fixtures and production reconnect soak tests remain separate verification gates.

## 7. Production gates

Before public deployment, add:
- cross-process account locking and event fanout;
- general per-request rate limiting and abuse controls;
- metrics, structured audit logging and alerting;
- backup/restore drills and database retention policy;
- concurrency/load tests and live SignalR soak tests;
- reverse-proxy/TLS configuration and trusted-proxy policy for client-IP quotas.


## 7.1 Controlled Runflare staging deployment

For the controlled test environment, build the Dockerfile from `main`. The
multi-stage image builds the React terminal and serves it from the same origin
as the FastAPI service. Expose container port `8000` and attach the platform's
persistent volume to `/app/data`; configure
`TRADING_DATABASE_PATH=/app/data/trading.sqlite3`.

The Docker entrypoint starts with the container's initial user, prepares only
the SQLite database directory and existing database/WAL files for UID/GID
`10001`, verifies that the `app` user can create and remove a file on the
mounted volume, and then drops privileges with `gosu` before starting the
service. The application itself therefore still runs unprivileged. If the
platform's volume does not permit ownership changes, startup stops with an
explicit storage-permission error; configure the volume owner as UID/GID
`10001` or grant the container permission to initialize it. Do not solve this
by moving the live database to `/tmp` or by running multiple replicas.

Configure `TRADING_ADMIN_KEY`, `ACCOUNT_KEY_PEPPER`, the seven-symbol
`BIQUOTE_SYMBOLS` list, Biquote REST/SignalR URLs and the quote freshness
settings as runtime environment variables/secrets. Do not pass secrets as
Docker build arguments or commit them. Leave `TRADING_CORS_ORIGINS` set to the exact HTTPS origin of the service
domain, even when the terminal is served by this same-origin image; the API
checks the browser WebSocket Origin against this allowlist. Do not use
wildcards or include a path/trailing slash. Enable WebSocket support for the
service domain and verify that the browser connection upgrades to WSS.

Run one replica only. Verify that `GET /` serves the terminal,
`GET /health` returns 200, and `GET /ready` becomes 200 only after the
catalogue, SignalR subscriptions and all configured quotes are fresh. Then
perform the acceptance scenarios in [the staging test plan](STAGING_TEST_PLAN.md).

A persistent volume protects the live SQLite file from container replacement,
but it is not a backup. Before relying on the environment, perform an explicit
backup and restore test and verify the volume survives a platform redeploy.

## 8. Docker deployment

After copying and editing `.env`:

    docker compose up -d --build
    docker compose ps
    docker compose logs -f trading

The Compose service binds to `127.0.0.1:8000` on the host and persists SQLite data in the named `trading-data` volume. Put a TLS reverse proxy in front of it for remote access. The container runs as an unprivileged user and the image excludes `.env` and database files.

Stop without deleting account data:

    docker compose down

Destructive removal of the persistent database volume (do not run unless intended):

    docker compose down -v

Keep exactly one service replica. The current engine state, shared QuoteStore and WebSocket event fanout are process-local; horizontal replicas are not supported until cross-process coordination is implemented.


## 9. Synthetic tick-dispatch benchmark

Run from the repository root after installing the project extras:

    PYTHONPATH=src python scripts/benchmark_runtime.py --accounts 20 --ticks-per-symbol 100

The script creates a temporary SQLite database, provisions synthetic accounts, warms the account lease/cache path, and dispatches synthetic quotes for all seven configured target symbols. It reports account-creation time, dispatch throughput and p50/p95/max latency. It does not connect to Biquote, create positions, exercise order fills/SL/TP/stop-out, simulate concurrent HTTP traffic, or validate a production capacity limit. Run it on the actual deployment host and preserve the output for comparisons between releases.

## 10. SQLite backup and restore

The repository includes a standard-library backup utility that uses SQLite's
online backup API, so it captures a consistent database even when WAL mode is
enabled.

Create and verify a backup. The default rotation keeps at least the newest 14 timestamped backups and all timestamped backups younger than 30 days:

    python scripts/sqlite_backup.py backup --database data/trading.sqlite3
    python scripts/sqlite_backup.py verify --backup data/backups/trading-YYYYMMDDTHHMMSSZ.sqlite3

The default backup directory is a `backups/` subdirectory beside the database,
so with the Runflare database at `/app/data/trading.sqlite3`, backups are stored
under `/app/data/backups/` on the same persistent volume. Run retention cleanup
independently when needed:

    python scripts/sqlite_backup.py prune --directory /app/data/backups --keep-last 14 --retention-days 30

For restore, stop the trading service first. The utility refuses to overwrite an
existing database unless `--force` is supplied. With `--force`, it first
creates a verified `.pre-restore-<timestamp>` safety copy of the current
database, then restores and verifies the selected backup:

    python scripts/sqlite_backup.py restore --backup backups/pre-test.sqlite3 --database data/trading.sqlite3 --force

The service now creates an integrity-checked online backup immediately after
startup and repeats it at the configured interval (default 24 hours). It
retains at least the newest 14 timestamped backups and all timestamped backups
younger than 30 days. By default, backups are written beside the database under
`/app/data/backups/` on the same persistent volume. Set `TRADING_BACKUP_DIR`
to a separately mounted persistent volume when available.

A same-volume backup does not protect against volume loss. Copy verified backup
files to a separate secure location and practice restoring one before the
hosted test environment is considered recoverable. Never commit backup files
or database contents. Stop the trading service before a manual restore so no
process can write to the destination database.
