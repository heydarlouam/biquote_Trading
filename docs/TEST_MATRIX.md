# Conformance Test Matrix

Check a scenario only after an automated test exists, passes, and its result is recorded. Initial expectations are provisional until verified against the reference.

## Read-only live API smoke tests
- [ ] Existing account summary: `GET /api/demo/account` returns JSON with core fields.
- [ ] Existing account positions: `GET /api/demo/positions` succeeds.
- [ ] Existing account orders: `GET /api/demo/orders` succeeds.
- [ ] Existing account history: `GET /api/demo/history` succeeds.
- [ ] Missing `X-Demo-Key` is rejected.
- [ ] Optional known-symbol instrument lookup succeeds.
- Implementation: `tests/test_demo_api_readonly.py`; manual workflow: `.github/workflows/biquote-demo-smoke.yml`.
- Status: implemented, awaiting first live GitHub Actions run. Do not mark the cases passed before reviewing the run.

## Accounts
- [ ] Create with defaults; capture response and one-time key behavior.
- [x] Create with custom balance/leverage/risk settings — one observed Playground capture (balance=100, leverage=300, stopOutLevel=0; HTTP 201); sanitized fixture: `tests/fixtures/biquote/accounts.create.custom_balance_leverage_stopout_zero.json`.
- [ ] Validate balance, leverage, stop-out, margin-call level and name bounds.
- [ ] Get with valid/missing/invalid key.
- [ ] Update settings and verify persistence.
- [ ] Reset and characterize effect on orders, positions and history.
- [ ] Delete and verify response/body.
- [ ] Cross-account isolation.

## Instruments and volume
- [ ] Known/unknown symbol lookup.
- [ ] Min, below-min, max and above-max volume.
- [ ] Exact volume step and off-step rejection.
- [ ] Missing broker metadata fallback.
- [ ] Missing currency conversion path.
- [ ] Contract size, currencies, precision and metadata provenance.

## Orders
- [ ] Market Buy at Ask; Market Sell at Bid.
- [ ] Buy/Sell Limit and Buy/Sell Stop trigger-side rules.
- [ ] Price-side, volume and SL/TP validation.
- [ ] Insufficient margin on market order.
- [ ] Pending margin reservation behavior.
- [ ] Modify with omitted price/volume/SL/TP.
- [ ] Cancel and event.
- [ ] Pending fill and insufficient-margin rejection.
- [ ] Market-closed pending behavior and order caps.

## Positions
- [ ] Buy close valuation uses Bid; Sell uses Ask.
- [ ] Opposite positions on same symbol.
- [ ] Modify SL/TP, omitted vs explicit null.
- [ ] Full close and history record.
- [ ] Partial close and valid remainder.
- [ ] Invalid partial close/remainder.
- [ ] Market-closed close and close-all behavior.
- [ ] Not-found and unauthorized operations.

## P/L, margin and risk
- [ ] Initial equity/balance and zero-margin behavior.
- [ ] Buy/Sell floating P/L.
- [ ] Margin across contracts and leverages.
- [ ] Equity, free margin and margin level formulas.
- [ ] Currency conversion and rounding boundaries.
- [ ] Leverage update with open positions.
- [ ] SL/TP trigger sides and gap execution.
- [ ] Margin-call behavior.
- [ ] Stop-out ordering, iterations and tie-break.
- [ ] Negative balance protection/history.

## History and realtime
- [ ] Newest-first order, max limit and cursor pagination.
- [ ] Close reason values.
- [ ] Every trade event payload.
- [ ] Account snapshot schema/cadence.
- [ ] Reconnect/resubscribe, duplicate and out-of-order events.
- [ ] State/event consistency after restart.

## Market data and resilience
- [ ] SignalR connect, subscribe and ReceiveTick parsing.
- [ ] Bid <= Ask, symbol and source timestamp validation.
- [ ] Reconnect and subscription restoration.
- [ ] Gap detection/backfill.
- [ ] Stale quotes never used for unsafe execution.
- [ ] Five-minute no-price behavior.
- [ ] REST 429/Retry-After and transient 5xx.
- [ ] Feed outage health degradation.

## Concurrency and release gates
- [ ] Concurrent close does not double-close.
- [ ] Concurrent orders cannot over-allocate margin.
- [ ] Cancel vs fill and SL/TP vs manual-close races.
- [ ] Duplicate retries do not duplicate financial effects.
- [ ] Crash/restart preserves transaction/event consistency.
- [ ] Unit and integration tests pass.
- [ ] Financial invariants have property-based tests.
- [ ] All documented endpoints have contract coverage.
- [ ] CI passes and test report/known limitations are published.

## Additional exact-contract cases from source review
- [ ] Create account returns HTTP 201 and accountKey is only available in creation response.
- [ ] Delete account returns HTTP 204 with empty body.
- [ ] Reset removes positions, pending orders and history, and restores or replaces balance.
- [ ] Update leverage re-margins every open position.
- [ ] Reject account update that would cause immediate stop-out.
- [ ] Omitted price/volume in order modification preserve values; omitted SL/TP clear values.
- [ ] Omitted stop fields in position modification clear those fields.
- [ ] closeAll skips positions whose markets are not quoting.
- [ ] Partial close validates both closed volume and remaining volume against instrument constraints.
- [ ] Profit currency conversion to USD; no conversion path yields instrument_not_tradable.
- [ ] Stop-out closes largest-loss position first and repeats until recovery; test stopOutLevel zero.
- [ ] Negative balance reset occurs only after no positions remain; deal history retains actual loss.
- [ ] SignalR suppresses unchanged bid/ask updates; timestamp precision and sampling behavior.
- [ ] Reconnect resubscription plus history backfill; characterize missing/out-of-order updates.
- [ ] SDK reset close reason discrepancy: runtime reason values vs TypeScript declarations.
