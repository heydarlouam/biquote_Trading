# Local Trading Engine — Architecture and API

This document describes the local execution stack currently implemented in the repository. It distinguishes implemented behavior from reference assumptions and remaining release work.

## Runtime components

- domain.py: immutable Decimal-safe Instrument, Quote, Position and Side types.
- catalogue.py: trusted instrument metadata catalogue, official Biquote instrument provider and freshness-aware FX conversion graph.
- accounts.py: local account balance and risk settings aggregate.
- market_data.py: Biquote tick normalization and thread-safe latest quote storage.
- signalr.py: SignalR transport adapter, reconnect resubscription and injected backfill hook.
- runtime.py: feed lifecycle, multi-account quote fanout, execution/risk orchestration and FX rate updates from six-character currency/asset pair symbols.
- orders.py: market/pending order requests, pending triggers, executable pricing, partial close and SL/TP checks.
- engine.py: single-account mutation boundary, matching, realized P/L, history, risk checks and event generation.
- persistence.py: SQLite snapshots, account credential hashes and append-only event table.
- serialization.py: JSON-safe snapshot encoding and restart recovery.
- registry.py: multi-account creation and API-key resolution.
- api.py: optional FastAPI transport with single-account and registry-backed multi-account modes plus authenticated WebSocket event replay.

## Account creation and credentials

AccountRegistry generates a high-entropy account key once. It stores only an HMAC-SHA256 hash keyed by the configured pepper. The pepper must be kept in secret storage and must not be committed. The raw account key is returned only in CreatedAccount and cannot be recovered from the database. The registry enforces 20 account creations per IP per UTC day, expires accounts after 30 days of inactivity, and supports admin rotation/revocation.

Local product defaults for newly created accounts are: starting balance 0, leverage 300, stop-out level 0 and margin-call level 0. Existing accounts are not modified. The starting balance cap is 10,000,000. These defaults are enforced by AccountRegistry and covered by tests/test_registry.py.

Example:

    store = SQLiteStateStore("data/trading.sqlite3")
    registry = AccountRegistry(store, pepper=os.environ["ACCOUNT_KEY_PEPPER"])
    created = registry.create_account()
    engine = registry.get_engine(created.account_key)

## Persistence model

SQLite uses WAL mode and a busy timeout. Each engine event commits:
1. the latest serialized account/position/order/history/quote/idempotency snapshot; and
2. the corresponding append-only event row.

Both writes are inside one SQLite transaction. Startup loads the latest snapshot and event stream. A write failure marks the in-memory engine unavailable; the service must restart and recover from the last committed snapshot rather than continue from uncertain state.

The database currently has:
- account_snapshots: one JSON snapshot per local account;
- trade_events: ordered event rows per account;
- account_credentials: unique HMAC key hash and revocation state.

This is a compact first persistence implementation. Cross-process account locking, schema migration tooling, backups and crash-injection testing remain required before production.


### Crash recovery and WebSocket disconnect behavior

SQLite is authoritative when an account engine is resolved. If its cached event cursor differs from the committed SQLite event sequence, or a previous persistence operation failed, the registry rebuilds the in-memory account from the last committed snapshot and complete event stream. Recovery is refused if the durable event sequence is incomplete or inconsistent with the snapshot; the service must not invent or replay uncommitted financial mutations. A disconnected WebSocket peer is treated as a normal client lifecycle event and is not sent a second close frame. Unexpected failures while reading durable account state or replaying events are contained to that WebSocket session: the server logs the failure, closes that connection with code 1011 when possible, and keeps the HTTP/ASGI process available for other clients. This transport isolation does not silently repair a corrupt account journal; the affected account remains blocked until its durable state is repaired.

## Execution rules represented in the engine

- Market Buy opens at Ask; Market Sell opens at Bid.
- Buy position valuation/close uses Bid; Sell uses Ask.
- Buy Limit triggers when Ask <= requested price.
- Sell Limit triggers when Bid >= requested price.
- Buy Stop triggers when Ask >= requested price.
- Sell Stop triggers when Bid <= requested price.
- Pending orders reserve no margin until fill in the current implementation.
- Full/partial close validates closed volume and any remaining volume against instrument constraints.
- SL is evaluated before TP.
- Close-all skips positions without a fresh open-market quote.
- Margin availability is checked before a market fill.
- Account leverage changes re-margin existing positions.
- Local account liquidation is triggered only when equity <= 0; stop_out_level does not independently close positions. Liquidation closes every open position in insertion/opening order, cancels every pending order and marks the account LIQUIDATED. The order is deliberate and must not be changed to largest-loss-first. Margin call is alert-only: it emits a transition event and does not close positions, cancel pending orders or block new orders. The stop-out percentage is retained as a validated account setting for compatibility and display, but the local runtime does not use it to close positions or reject settings updates. It is not a liquidation trigger; only equity <= 0 can liquidate the account.
- Negative balance is reset only after all positions are closed; the realized loss remains in history/events.

The local liquidation and margin-call rules above are product decisions, not claims about upstream Biquote behavior. Exact numeric rounding and upstream reference boundary behavior remain separate black-box questions.

## HTTP API

The optional FastAPI adapter is created with:

    app = create_app(engine, quote_store, instrument_catalogue, api_key=account_key)

For a multi-account service:

    app = create_app(None, quote_store, instrument_catalogue,
                     registry=registry, admin_key=os.environ["TRADING_ADMIN_KEY"])

Trading routes accept X-API-Key or the Biquote-compatible X-Demo-Key. The app supports single-account mode and registry-backed multi-account mode. In multi-account mode, POST /accounts is protected by X-Admin-Key and creates a one-time account key; all account routes resolve the key through AccountRegistry. The registry stores only HMAC hashes of account keys. Admins can rotate a key or revoke/delete an account. The service factory applies an exact TRADING_CORS_ORIGINS allowlist to browser REST requests and WebSocket Origin validation; wildcard origins are rejected.

Implemented routes:
- GET /health (liveness)
- GET /ready (requires fresh quotes for all configured feed symbols)
- POST /accounts (admin key, registry mode)
- POST /accounts/{accountId}/rotate-key (admin key)
- DELETE /accounts/{accountId} (admin key)
- GET/PATCH/DELETE /account
- POST /account/reset
- GET /instruments and GET /instruments/{symbol}
- GET/POST /orders
- PATCH/DELETE /orders/{order_id}
- GET /positions
- PATCH /positions/{position_id}
- POST /positions/{position_id}/close
- POST /positions/close-all
- GET /history
- POST /ws/ticket (authenticated; returns a single-use ticket valid for 30 seconds)
- WebSocket /ws/events?after=SEQUENCE (native clients may use account-key headers; browser clients use the ticket query parameter and an allowed Origin)

The `/api/demo` route prefix aliases the local routes. Financial numbers accept decimal strings and JSON numbers; decimal strings are recommended for exact client-side handling. Order placement and position close support Idempotency-Key. Browser clients first POST `/ws/ticket` with X-Demo-Key, then connect to `/ws/events?ticket=...`; the ticket is one-use and expires after 30 seconds. Redact ticket query strings in reverse-proxy access logs. The API intentionally does not invent an instrument catalogue or FX feed; those must be injected by the host application.

## Operational wiring

The host application is responsible for:
1. loading verified instrument metadata;
2. creating TradingRuntime with AccountRegistry (or one TradingEngine), the verified symbol list, quote store and any verified backfill callback;
3. supplying fresh FX conversion rates for foreign profit currencies;
4. starting/stopping TradingRuntime with application lifecycle;
5. creating the FastAPI app and protecting the admin key/account-key pepper in secret storage;
6. closing SQLiteStateStore cleanly at shutdown.

An environment-driven single-worker ASGI service and CLI assemble the catalogue, SQLite registry, shared market-data runtime and authenticated FastAPI app. Cross-process WebSocket fanout, bounded event retention, general request throttling, metrics and production soak tests remain integration tasks.

## Verification

Deterministic unit/API tests are run in GitHub Actions. Fake transport tests do not establish live SignalR conformance. The live integration gates remain:
- verify Subscribe argument signature;
- capture raw ReceiveTick and ReceiveSubscriptionState payloads;
- identify and implement the official short-history backfill route;
- run reconnect and feed-soak tests;
- verify all order/account edge cases against sanitized reference fixtures.

## Commission and order-volume policy

The local engine charges USD 40 per 1.00 lot on entry, rounded to cents (USD 0.40 per 0.01 lot). Every market or pending order is limited to 1.00 lot. Market entry charges immediately; pending entry charges only when the matching engine fills it. Pending placement, modification, cancellation and rejection do not charge commission. Entry commission is deducted from Balance once and included in the free-margin affordability check. Each closed deal records gross realized P/L, its proportional share of entry commission and net P/L. Partial closes create independent deal records and allocate the remaining commission without double-charging. Account credits have no funding fee and credit the full amount.
