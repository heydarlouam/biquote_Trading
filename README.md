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
- Optional authenticated FastAPI adapter for account, instrument, order, position and history routes.
- Biquote SignalR tick adapter with reconnect/resubscription and injectable backfill.

## Quick start

Install core, feed and API dependencies:

    python -m pip install -e ".[market-data,api]"

Create a persistent local account:

    import os
    from biquote_trading import AccountRegistry, SQLiteStateStore

    store = SQLiteStateStore("data/trading.sqlite3")
    registry = AccountRegistry(store, pepper=os.environ["ACCOUNT_KEY_PEPPER"])
    created = registry.create_account()
    print(created.account_id)
    print(created.account_key)  # return once; never log or commit this secret
    engine = registry.get_engine(created.account_key)

Create the HTTP application after loading your trusted instrument catalogue and starting the quote feed:

    from biquote_trading import QuoteStore, InstrumentCatalogue, create_app

    quotes = QuoteStore()
    catalogue = InstrumentCatalogue()  # populate from a trusted instrument source
    app = create_app(engine, quotes, catalogue, api_key=created.account_key)

Run with:

    uvicorn your_module:app --host 127.0.0.1 --port 8000

The HTTP adapter currently binds one engine/account per app instance. The registry supports multiple accounts and persistent recovery, but a multi-tenant HTTP gateway and account-scoped realtime transport are still separate integration work.

## HTTP routes

- GET /health
- GET/PATCH/DELETE /account, POST /account/reset
- GET /instruments, GET /instruments/{symbol}
- GET/POST /orders, PATCH/DELETE /orders/{order_id}
- GET /positions, PATCH /positions/{position_id}
- POST /positions/{position_id}/close, POST /positions/close-all
- GET /history

All routes except health require X-API-Key. Exact decimal values are sent as strings to avoid binary floating-point loss. Order placement and close accept Idempotency-Key.

## Important boundaries

- Instrument values must come from a trusted catalogue response.
- Foreign-currency P/L/margin requires an explicit fresh conversion rate; missing paths fail closed.
- SQLite snapshots and trade events commit together. Persistence failure makes the in-process engine fail closed so the service must restart from its last committed snapshot.
- The SignalR adapter is covered by fake-transport tests only. Live Subscribe signature, raw event payloads and official history backfill remain unverified.
- Stop-out boundary/tie-break, exact rounding and several edge cases still need sanitized black-box evidence.
- The HTTP app is a single-account adapter, not yet a multi-tenant production gateway. Production deployment still needs account-scoped auth/rate limits, account realtime delivery, operational monitoring and load/concurrency hardening.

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

Credentialed live Biquote smoke tests remain separate and must not run as part of ordinary local unit tests. Never commit API keys, account keys or peppers.
