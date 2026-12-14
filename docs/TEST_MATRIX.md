# Conformance Test Matrix

Check a scenario only after an automated test exists, passes, and its result is recorded. Initial expectations are provisional until verified against the reference.

## Accounts
- [ ] Create with defaults; capture response and one-time key behavior.
- [ ] Create with custom balance/leverage/risk settings.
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
