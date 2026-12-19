# Biquote Demo Trading — Python Reimplementation

A local Python demo-trading system guided by Biquote's documented behavior. Accounts, balances, orders, positions, history and execution are owned by this project. Biquote is the market-data source and behavioral reference, not the trading ledger.

## Implemented

- Decimal-safe domain and valuation core.
- Instrument metadata catalogue with provenance; no guessed contract sizes, precision or volume limits.
- Freshness-aware FX conversion graph with direct, inverse and triangulated rates.
- Local account aggregate, settings validation and leverage re-margining.
- Market Buy/Sell at Ask/Bid; pending Limit/Stop triggers use the documented executable side.
- Full/partial close, SL/TP, close-all, history and sequenced trade events.
- Margin checks, alert-only Margin Call (never blocks orders or closes trades), equity-zero full-account liquidation in position insertion order, pending-order cancellation, negative-balance protection and admin-only account reactivation. New accounts default to USD 0 balance, 300 leverage, 0 stop-out and 0 margin-call; existing accounts are unchanged.
- Last-known Bid/Ask valuation remains available while a market is closed or a quote ages; fresh open-market quotes are still required for normal execution.
- Idempotency keys and transactional SQLite state/event snapshots with restart recovery.
- Multi-account registry that returns API keys once and stores only HMAC hashes.
- Registry-backed multi-account FastAPI gateway with admin-only account creation and per-account API keys.
- Biquote instrument contract provider using the official per-symbol demo instrument endpoint.
- Account-scoped WebSocket event stream with authentication, sequence-based replay and one-time 30-second browser tickets (no API key in the WebSocket URL).
- Biquote SignalR tick adapter with reconnect/resubscription and injectable backfill. The adapter uses signalrcore 1.x `on_reconnect` (successful reconnect after SequenceMessage), confirms recovered subscriptions from state/live ticks, and exposes subscription readiness.
- TradingRuntime fan-out of accepted feed ticks to every active account, including accounts created after feed startup.

## Quick start

Install the application, SignalR client and API dependencies:

    python -m pip install -e ".[market-data,api]"

Create the environment file and configure the required secrets and symbols:

    cp .env.example .env

Edit `.env`:
- Set `TRADING_ADMIN_KEY` to a random secret of at least 24 characters.
- Set `ACCOUNT_KEY_PEPPER` to a separate random secret of at least 32 characters.
- Set `BIQUOTE_SYMBOLS` to the exact symbols to trade. Instrument metadata is fetched from Biquote during service startup. The API process may start while Biquote is unavailable, but it remains not ready (HTTP 503) and trading fails closed until metadata for every configured symbol is loaded and fresh market quotes/subscriptions are available.
- Set `TRADING_CORS_ORIGINS` to comma-separated exact browser origins (scheme + host + optional port) used by the React + TypeScript web terminal. Wildcards and paths are rejected; leave empty to disable browser CORS and reject browser WebSocket origins.
- If any configured instrument reports a non-USD `profitCurrency`, set `BIQUOTE_FX_SYMBOLS` to the actual Biquote USD conversion pair(s). The service does not guess FX symbols.
- Live quotes must be no older than `QUOTE_STALE_AFTER_SECONDS` (default: 5 seconds). Historical backfill age is configured separately by `BIQUOTE_HISTORY_MAX_AGE_SECONDS`.
- For non-USD profit currencies, `/ready` remains HTTP 503 until a fresh FX conversion path to USD is available.

Start the complete service:

    python -m biquote_trading

Equivalent Uvicorn command:

    uvicorn biquote_trading.asgi:app --env-file .env --host 127.0.0.1 --port 8000 --workers 1 --no-access-log --no-proxy-headers

The service factory creates the SQLite registry, fetches the instrument catalogue, builds the authenticated FastAPI app, and starts/stops the shared Biquote feed with the ASGI lifecycle. The registry-wide runtime sends each accepted quote to every active account, including accounts created after the feed has started. Pending fills, SL/TP, account valuation and risk checks therefore run for all registered accounts.

Create accounts through POST /accounts using X-Admin-Key. The response includes a one-time accountKey. Use that key as X-API-Key for that account's trading routes. Never log or commit account keys, admin keys or peppers.

The registry enforces 20 account creations per client IP per UTC day and expires accounts after 30 days of inactivity. When deployed behind a reverse proxy, set `TRADING_TRUSTED_PROXY_CIDRS` to the exact proxy source IPs/CIDRs (comma-separated). Only requests whose immediate TCP peer matches one of those networks may supply `X-Forwarded-For`; the service walks the chain from the trusted side and ignores forwarded headers from all other peers. The built-in entry point disables Uvicorn proxy-header rewriting so this application-level trust check sees the real TCP peer. The test-only `tests/fixtures/sitecustomize.py` is loaded through `PYTHONPATH` only by the integration test subprocess; never add `tests/fixtures` to a production service `PYTHONPATH`, because it deliberately substitutes the external catalogue and feed runtime. If launching Uvicorn directly, include `--no-proxy-headers`; do not enable Uvicorn proxy rewriting ahead of this policy. Leave this setting empty when the service is directly exposed. Do not add broad public ranges. The WebSocket endpoint /ws/events accepts X-API-Key and an after sequence cursor, replays account events and streams account valuation once per second.

**Deployment boundary:** run one application worker. SQLite snapshots and account engine locks are currently process-local; multiple Uvicorn workers or multiple service instances are not safe until cross-process transaction locking and event fanout are implemented. Cross-process replay, general per-request throttling, audit logging and production monitoring remain release gates.

## Local one-command setup

From the repository root, run `python3 scripts/local.py`. It creates an isolated `.venv`, installs the API and Biquote market-data dependencies, creates `.env` with fresh local secrets when needed, and starts the single-worker service. In a second terminal, run `python3 scripts/test.py` for the deterministic test suite. See [Local testing](docs/LOCAL_TESTING.md) for readiness checks and account creation.

## Docker quick start

After creating and editing `.env` from `.env.example`:

    docker compose up -d --build
    docker compose ps
    docker compose logs -f trading

The multi-stage image builds the React terminal with Node 22 and serves it from the same origin as the FastAPI API; no separate frontend service or browser CORS origin is required for this layout. The image runs as a non-root user and persists SQLite data in the `trading-data` volume. The host port is bound to loopback; place a TLS reverse proxy in front of it for remote access. Keep one service replica until cross-process state and event coordination are implemented. See [the service runbook](docs/SERVICE_RUNBOOK.md) for deployment and recovery steps.

## HTTP routes

- GET /health (liveness)
- GET /ready (feed readiness; HTTP 503 until the backend transport is connected, symbol subscriptions are confirmed, metadata exists for every configured trade symbol, all open/unknown-market feed symbols have fresh quotes (explicitly closed markets may use a stored last-known quote) and every non-USD profit currency has a fresh conversion path to USD)
- POST /accounts (admin key)
- POST /accounts/{accountId}/rotate-key (admin key)
- DELETE /accounts/{accountId} (admin key)
- GET/PATCH/DELETE /account, POST /account/reset
- GET /instruments, GET /instruments/{symbol}
- GET /quotes (authenticated latest market Bid/Ask snapshot)
- GET/POST /orders, PATCH/DELETE /orders/{order_id}
- GET /positions, PATCH /positions/{position_id}
- POST /positions/{position_id}/close, POST /positions/close-all
- GET /history
- POST /ws/ticket (authenticated; returns a single-use browser ticket valid for 30 seconds)
- WebSocket /ws/events?after=SEQUENCE (native clients may use X-Demo-Key/X-API-Key; browser clients use ?ticket=)

The original routes and Biquote-compatible `/api/demo` aliases are available. Trading routes accept either `X-API-Key` or `X-Demo-Key`; admin account creation, key rotation and account deletion require `X-Admin-Key`. Browser WebSocket clients first call `POST /ws/ticket` with their account key, then connect with the one-time 30-second ticket; configure `TRADING_CORS_ORIGINS` and redact ticket query strings from proxy access logs. The API accepts decimal strings and numeric JSON values (strings are recommended for exact client-side decimal handling). The Biquote-compatible route prefix is /api/demo; short local aliases remain available. Order placement and close accept Idempotency-Key.

## Important boundaries

- Instrument values must come from a trusted catalogue response.
- Foreign-currency P/L/margin requires a fresh conversion path to USD. Configure actual FX pairs in BIQUOTE_FX_SYMBOLS; runtime ticks refresh the shared FXRateBook and missing/stale paths fail closed.
- SQLite snapshots and trade events commit together. Persistence failure makes the in-process engine fail closed so the service must restart from its last committed snapshot.
- Live SignalR was verified for all seven configured symbols on one connection; a controlled client restart also resubscribed the full list and attempted history backfill for every symbol. Unexpected network-drop/automatic-reconnect soak remains unverified.
- Local liquidation is triggered only when account equity is zero or negative. It closes all open positions at their last accepted executable-side Bid/Ask and cancels all pending orders in one durable account transition. Pending-only accounts are evaluated before a tick can trigger a fill, so a zero-equity pending order cannot escape liquidation by being rejected during fill processing. This is a deliberate local simulation policy, not a claim about Biquote server behavior.
- Exact rounding and several reference edge cases still need sanitized black-box evidence.
- General API rate limits and durable admin audit records are implemented for the single-worker deployment. Distributed rate limiting, cross-process realtime fanout, monitoring and load/concurrency hardening remain production-scale work.

## Documentation

- Roadmap: ROADMAP.md
- Local engine architecture and API: docs/LOCAL_TRADING_ENGINE.md
- HTTP API reference: docs/API.md
- Behavioral specification: docs/BIQUOTE_DEMO_TRADING_SPEC.md
- Market data adapter: docs/MARKET_DATA_ADAPTER.md
- Research register: docs/RESEARCH_NOTES.md
- OpenAPI review: docs/OPENAPI_REVIEW.md
- Conformance test matrix: docs/TEST_MATRIX.md
- Black-box runbook: docs/BLACK_BOX_RUNBOOK.md
- Architecture decisions: docs/DECISIONS.md
- Implementation status: docs/IMPLEMENTATION_STATUS.md
- Service runbook: docs/SERVICE_RUNBOOK.md
- Staging / pre-production test plan: docs/STAGING_TEST_PLAN.md
- Changelog: CHANGELOG.md

## Tests

    PYTHONPATH=src python -m unittest discover -s tests -p "test_*.py" -v

Live instrument metadata verification passed for all seven configured symbols at leverage 100. SignalR live subscription and history passed for XAUUSD. See the run links below. The deterministic end-to-end acceptance suite covers pending fill, SL/TP, P/L, close, stop-out, negative-balance protection and SQLite restart recovery.


## 2026-12-14 live Biquote verification
- [x] Live instrument metadata workflow run 2 succeeded for BTCUSD, ETHUSD, UKOIL, US30, USOIL, XAGUSD and XAUUSD at leverage 100: https://github.com/heydarlouam/biquote_Trading/actions/runs/49268420318.
- [x] All seven instruments were returned as tradable with positive contract size, valid min/max volume, positive volume step, digits and USD profit currency.
- [x] Metadata provenance was `broker` for BTCUSD, ETHUSD, UKOIL, US30 and USOIL; it was `config` for XAGUSD and XAUUSD. Preserve this distinction.
- [x] Live SignalR workflow run 3 succeeded for XAUUSD: REST history returned valid rows and the Python SignalR client connected, subscribed and received a live ReceiveTick event: https://github.com/heydarlouam/biquote_Trading/actions/runs/49268553842.
- [x] Live SignalR workflow run 4 received a live Tick for each of BTCUSD, ETHUSD, UKOIL, US30, USOIL, XAGUSD and XAUUSD on one SignalR connection; controlled stop/start resubscribed all symbols and invoked history backfill for each without test errors: https://github.com/heydarlouam/biquote_Trading/actions/runs/49269995261.
- [x] Updated `.env.example` to configure all seven verified target instruments.
- [ ] Unexpected network interruption, signalrcore automatic reconnect and sustained reconnect/backfill soak remain unverified.

## Web terminal

A React + TypeScript browser terminal is available in [`web/`](web/). It covers user trading, account settings, positions, pending orders, history, admin account operations, backend health/readiness, WebSocket events, a read-only API smoke suite and an API explorer. See [Web Terminal setup and API coverage](docs/WEB_TERMINAL.md).
