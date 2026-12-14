# Biquote Demo Trading — Python Reimplementation

A local Python demo-trading system guided by Biquote's documented behavior. Accounts, balances, orders, positions, history and execution are owned by this project. Biquote is the market-data source and behavioral reference, not the trading ledger.

## Implemented

- Decimal-safe domain and valuation core.
- Instrument metadata catalogue with provenance; no guessed contract sizes, precision or volume limits.
- Freshness-aware FX conversion graph with direct, inverse and triangulated rates.
- Local account aggregate, settings validation and leverage re-margining.
- Market Buy/Sell at Ask/Bid; pending Limit/Stop triggers use the documented executable side.
- Full/partial close, SL/TP, close-all, history and sequenced trade events.
- Margin checks, Margin Call, largest-loss-first Stop Out and negative-balance reset.
- Idempotency keys and transactional SQLite state/event snapshots with restart recovery.
- Multi-account registry that returns API keys once and stores only HMAC hashes.
- Registry-backed multi-account FastAPI gateway with admin-only account creation and per-account API keys.
- Biquote instrument contract provider using the official per-symbol demo instrument endpoint.
- Account-scoped WebSocket event stream with authentication and sequence-based replay.
- Biquote SignalR tick adapter with reconnect/resubscription and injectable backfill.
- TradingRuntime wiring accepted feed ticks into order fills, SL/TP processing and account risk evaluation.

## Quick start

Install core, feed and API dependencies:

    python -m pip install -e ".[market-data,api]"

Create the persistent registry and authenticated multi-account API:

    import os
    from biquote_trading import AccountRegistry, SQLiteStateStore, FXRateBook
    from biquote_trading import QuoteStore, InstrumentCatalogue, BiquoteDemoInstrumentProvider
    from biquote_trading import TradingRuntime, create_app

    store = SQLiteStateStore("data/trading.sqlite3")
    fx_rates = FXRateBook(max_age_seconds="300")
    registry = AccountRegistry(store, pepper=os.environ["ACCOUNT_KEY_PEPPER"],
                               conversion_rates=fx_rates)
    quotes = QuoteStore()
    provider = BiquoteDemoInstrumentProvider()
    catalogue = InstrumentCatalogue(provider.fetch_many(["XAUUSD", "BTCUSD"], leverage=100))
    runtime = TradingRuntime(registry, ["XAUUSD"], quote_store=quotes)
    runtime.start()
    app = create_app(
        None, quotes, catalogue,
        registry=registry,
        admin_key=os.environ["TRADING_ADMIN_KEY"],
    )

Create accounts through POST /accounts using X-Admin-Key. The response includes a one-time account_key. Use that key as X-API-Key for all trading routes. Never log or commit account keys, admin keys or peppers.

Run with:

    uvicorn your_module:app --host 127.0.0.1 --port 8000

The registry supports multiple independent accounts and restart recovery. It enforces 20 account creations per IP per UTC day and expires accounts after 30 days of inactivity. When instruments use non-USD profit currencies, include the required six-character currency pairs in the runtime subscription list; TradingRuntime refreshes the FXRateBook from those live ticks. The WebSocket endpoint /ws/events accepts X-API-Key and an after sequence cursor, replays trade events and streams account valuation once per second. Cross-process event fanout and general per-request throttling remain release tasks. Admin key rotation/revocation and the source-defined account-creation quota are implemented.

## HTTP routes

- GET /health
- POST /accounts (admin key)
- POST /accounts/{accountId}/rotate-key (admin key)
- DELETE /accounts/{accountId} (admin key)
- GET/PATCH/DELETE /account, POST /account/reset
- GET /instruments, GET /instruments/{symbol}
- GET/POST /orders, PATCH/DELETE /orders/{order_id}
- GET /positions, PATCH /positions/{position_id}
- POST /positions/{position_id}/close, POST /positions/close-all
- GET /history
- WebSocket /ws/events?after=SEQUENCE

All routes except health and admin-only account creation require X-API-Key. Exact decimal values are sent as strings to avoid binary floating-point loss. Order placement and close accept Idempotency-Key.

## Important boundaries

- Instrument values must come from a trusted catalogue response.
- Foreign-currency P/L/margin requires an explicit fresh conversion rate; missing paths fail closed.
- SQLite snapshots and trade events commit together. Persistence failure makes the in-process engine fail closed so the service must restart from its last committed snapshot.
- The SignalR adapter is covered by fake-transport tests only. Live Subscribe signature, raw event payloads and official history backfill remain unverified.
- Stop-out boundary/tie-break, exact rounding and several edge cases still need sanitized black-box evidence.
- Production deployment still needs cross-process realtime fanout, key rotation/revocation administration, rate limits, monitoring and load/concurrency hardening.

## Documentation

- Roadmap: ROADMAP.md
- Local engine architecture and API: docs/LOCAL_TRADING_ENGINE.md
- Behavioral specification: docs/BIQUOTE_DEMO_TRADING_SPEC.md
- Market data adapter: docs/MARKET_DATA_ADAPTER.md
- Research register: docs/RESEARCH_NOTES.md
- OpenAPI review: docs/OPENAPI_REVIEW.md
- Conformance test matrix: docs/TEST_MATRIX.md
- Black-box runbook: docs/BLACK_BOX_RUNBOOK.md
- Architecture decisions: docs/DECISIONS.md
- Implementation status: docs/IMPLEMENTATION_STATUS.md
- Changelog: CHANGELOG.md

## Tests

    PYTHONPATH=src python -m unittest discover -s tests -p "test_*.py" -v

Credentialed live Biquote smoke tests remain separate and must not run as part of ordinary local unit tests.
