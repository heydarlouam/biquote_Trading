# Biquote Demo Trading — Behavioral Specification

**Status:** Draft; requires current-source verification and black-box tests.  
Evidence labels: DOCUMENTED (explicit docs), SDK (client surface), OBSERVED (reproduced), INFERRED (not confirmed), UNKNOWN (needs research).

## 1. REST operation inventory
The inspected material describes these 15 operations. Exact schemas, status codes and optional-field semantics must be checked against current OpenAPI/Playground.

| # | Method | Path | Purpose |
|---:|---|---|---|
| 1 | POST | /api/demo/accounts | Create account |
| 2 | GET | /api/demo/account | Get account |
| 3 | PATCH | /api/demo/account | Update settings |
| 4 | POST | /api/demo/account/reset | Reset |
| 5 | DELETE | /api/demo/account | Delete |
| 6 | POST | /api/demo/orders | Place order |
| 7 | GET | /api/demo/orders | List orders |
| 8 | PATCH | /api/demo/orders/{id} | Modify pending order |
| 9 | DELETE | /api/demo/orders/{id} | Cancel pending order |
| 10 | GET | /api/demo/positions | List positions |
| 11 | PATCH | /api/demo/positions/{id} | Modify position |
| 12 | POST | /api/demo/positions/{id}/close | Close/partial close |
| 13 | POST | /api/demo/positions/close-all | Close all eligible |
| 14 | GET | /api/demo/history | History |
| 15 | GET | /api/demo/instruments/{symbol} | Instrument details |

Account-scoped calls use X-Demo-Key. The creation response reportedly reveals the key once. Keep it secret; never commit keys or live fixtures.

## 2. Python SDK surface
Inspected Biquote client methods include tick/latest/OHLC/symbols/search/active/gainers/losers/most_active/market_summary/calendar/news and demo account creation/access. DemoAccount methods include summary/update/reset/delete/order/buy/sell/orders/modify_order/cancel_order/positions/modify_position/close/close_all/history/instrument. This is a method inventory, not proof of complete server behavior.

## 3. Market data and SignalR
- Tick hub: https://biquote.io/hubs/tick
- Client Subscribe(symbols: string[]) with all symbols passed as one array argument; Unsubscribe(symbols: string[]) removes the same array.
- Tick callback ReceiveTick.
- REST tick history: GET /api/{symbol}/history?count=1..1000; records are oldest-first, newest last.
- Account realtime: SubscribeAccount(accountKey), ReceiveTrade and ReceiveAccount; snapshots described as approximately once per second.
- CFD last/volume may be zero; use bid/ask or mid.
- Payload may include marketState, stale and quoteAgeSeconds.
- Quotes older than five minutes may be stale; allow_stale=False reportedly rejects them.
- Anonymous REST limit reported as 15,000 requests/minute/IP; streaming described as unmetered. Reconfirm current terms.
- Batch latest uses repeated symbols query parameters, not comma-separated values.

## 4. Trading semantics
Market Buy opens at Ask; Market Sell at Bid. Buy valuation/close uses Bid; Sell valuation/close uses Ask.

Pending triggers:
- Buy Limit: Ask <= pending price.
- Sell Limit: Bid >= pending price.
- Buy Stop: Ask >= pending price.
- Sell Stop: Bid <= pending price.

Pending orders reportedly reserve no margin until triggered. Insufficient margin at trigger reportedly rejects the order and emits order_rejected.

Orders and SL/TP are reportedly evaluated against sampled quotes. A gap through a trigger may fill at the far-side executable quote; a momentary touch between samples may be missed. These sampling details need controlled verification.

The simulator is described as having no slippage, commission or swap. If no quote arrives for five minutes, market may be considered closed: market orders/manual closes fail market_closed, while pending orders/stops wait. Verify current behavior.

## 5. Margin, equity and P/L
Reported formulas:
- Margin = lots × contract size × open price / leverage, converted to account currency where applicable.
- Equity = balance + floating P/L.
- Free margin = equity − used margin.
- Margin level = equity / used margin × 100; null when used margin is zero.

Buy P/L = (close-side price − entry) × lots × contract size. Sell P/L = (entry − close-side price) × lots × contract size.

Currency conversion, rounding, instrument-specific profit calculation and leverage changes with open positions are high-priority unknowns. Do not implement from simplified formulas until characterized.

## 6. Risk behavior — upstream Biquote reference observations
The statements in this section describe reported upstream Biquote behavior only. They are not the policy implemented by this local engine.
- Margin call reportedly emits a warning and does not itself close positions.
- Upstream stop-out reportedly closes the largest losing position first, repeating until recovery. This must not be confused with the local engine equity-only liquidation policy below.
- Negative balance protection reportedly resets balance to zero after all positions close while history retains the loss.
- Opposite positions on the same symbol reportedly remain separate and each consumes margin.
Tie-breaks, threshold comparisons, event ordering and recovery condition remain UNKNOWN.

## 7. Instruments
Metadata may come from config, broker, catalogue or defaults. Supplied examples: gold 100 oz/lot; silver 5,000 units/lot. Fallback volume bounds reportedly min 0.01, max 1000, step 0.01. Treat as provisional; capture actual instrument responses, currencies, precision and provenance.

## 8. History and events
History reportedly newest-first, max limit 500, with before cursor based on last ID. Close reasons: user, stop_loss, take_profit, stop_out.

Reported trade events: position_opened, position_closed, position_modified, order_placed, order_modified, order_cancelled, order_rejected, margin_call, stop_out, negative_balance_reset. Capture exact payloads, IDs, timestamps, order and delivery guarantees.

## 9. Limits and errors reported
- 20 account creations/IP/day; 200 open positions/account; 200 pending orders/account.
- Inactive accounts may be deleted after 30 days.
- Upstream Biquote reference reports an initial balance default of $10,000; max $10,000,000.
- Upstream Biquote reference reports leverage 1–1000, default 100.
- Upstream Biquote reference reports stop-out 0–100, default 50.
- Upstream Biquote reference reports margin-call level from stop-out through 1000, default 100 (or stop-out if higher).
- **Local product defaults are different and authoritative for this repository:** new accounts start with balance 0, leverage 300, stop-out level 0 and margin-call level 0. Existing accounts are not modified.
- Name max 64 characters.
Reported errors: unauthorized, not_found, invalid_request, unknown_symbol, invalid_volume, invalid_price, invalid_stops, market_closed, insufficient_margin, instrument_not_tradable, limit_reached, account_limit.

Reconfirm every limit/default and HTTP status mapping against current server responses.

## 10. Unknowns to resolve
1. Exact schemas, optional/null behavior and error envelopes.
2. Status code mapping for all failures.
3. Decimal precision and rounding boundaries.
4. Currency conversion source, freshness and fallback.
5. Partial-close step and remainder validation.
6. Stop-out tie-break and stopping condition.
7. Concurrency serialization and idempotency.
8. SignalR reconnect/replay/duplicate/order guarantees.
9. Exact account expiry and IP-limit windows.
10. Current SDK version and data redistribution terms.

Implement trading locally. Biquote is the market-data source and reference, not the production ledger. Do not claim compatibility until endpoint and black-box tests pass.

## 11. Additional findings from SDK v0.4.0 and current official reference

- Official SDK release inspected: 0.4.0, dated 2026-11-27. Upstream tree commit: c781a2cf9ce636c3f3fc0bfd43bef14fc314411f.
- Account creation and order placement return HTTP 201. Account deletion returns HTTP 204 with no body.
- Reset clears positions, pending orders and history, then restores starting balance or applies supplied balance.
- Upstream reference: updating account settings is reportedly refused if the change would place the account immediately into stop-out. Changing leverage re-margins existing positions. Local implementation note: its settings-update guard rejects a requested stop-out level above the current margin level; this guard does not independently liquidate an account.
- Pending order modify: omitted price/volume preserve current values; omitted stopLoss/takeProfit clear those values.
- Position modify: stopLoss/takeProfit are replacement fields; omission clears the omitted stop.
- closeAll only closes positions whose markets are currently quoting.
- Partial close must close a valid volume and leave a valid remaining volume for that instrument.
- Instrument response includes contractSize, profitCurrency, minVolume, volumeStep, maxVolume, digits, source, tradable, leverage and marginPerLot. Profit is converted from instrument quote currency to USD using a live rate; missing conversion means instrument_not_tradable.
- Source values for contract metadata: config, broker, catalogue, default. Documented defaults: XAU 100 oz/lot; XAG 5,000 units/lot; FX pairs 100,000 units/lot; other default instruments 1 unit/lot. Broker-specific values override defaults where available.
- Upstream Biquote reference only: stop-out reportedly closes the position with the largest loss and repeats until recovery. This is not the local engine rule. Local liquidation occurs only when equity <= 0, closes every open position in insertion/opening order, cancels every pending order and marks the account LIQUIDATED. The local engine does not sort by loss.
- Negative balance protection applies after all positions are closed; balance resets to zero and a negative_balance_reset event is sent, while history preserves the real loss.
- SDK TypeScript type declares deal reason reset, while human reference lists user/stop_loss/take_profit/stop_out. This is a type/documentation discrepancy; runtime behavior must be probed.

## 12. SignalR delivery caveats
- Tick updates fire only when bid or ask changes; no-change updates are suppressed.
- Updates are sampled, can arrive multiple times per second, and timestamp precision is whole seconds.
- There are no sequence numbers; older updates may be dropped under load.
- After reconnect, clients must resubscribe and backfill short gaps from the symbol tick-history endpoint.
- Tick subscription seeding includes a subscription-state event with open/closed/unknown state according to the SDK changelog.
- Account subscription uses SubscribeAccount(accountKey), ReceiveTrade and ReceiveAccount. Account snapshots are approximately once per second; clients must subscribe again after reconnect.
- ReceiveSubscriptionState is retained as a legacy SDK/observed event handler, not treated as part of the current public tick hub contract.

## 13. SDK implementation notes
The Python client is a thin requests.Session wrapper with configurable base URL, optional X-API-Key and 10-second default timeout. BiquoteError exposes status, path, code and detail. Account-scoped calls send X-Demo-Key. The JavaScript package uses global fetch, has zero declared runtime dependencies and requires Node >=18. The SDK does not implement a local matching engine or account SignalR consumer.


## Local account lifecycle and last-known valuation policy

These are explicit policies of this local demo engine. They do not assert that the upstream Biquote Demo Trading API behaves the same way.

- Account status is persisted as `ACTIVE` or `LIQUIDATED`. Existing snapshots without a status are restored as `ACTIVE`.
- Local Stop Out is triggered only when account equity is zero or negative; configured Stop-out percentage does not independently force an early liquidation. The engine closes every open position using the latest accepted executable-side Bid/Ask, even if the market is closed or the quote has aged beyond the execution TTL.
- All pending orders are cancelled as part of the same liquidation transition. For pending-only accounts, risk is evaluated before the current tick can trigger a pending fill. The complete account snapshot, `account_liquidated` event and all resulting deal-history rows are committed in one SQLite transaction.
- If no accepted quote exists for any open position, liquidation fails closed and is deferred; the engine never invents a settlement price.
- Negative-balance protection is applied after all positions are settled. The real negative amount is retained in the liquidation event and the account balance is reset to zero.
- A `LIQUIDATED` account cannot place, fill, modify or close trades, change risk settings or reset its trading state. Account reads and trade history remain available.
- Only an admin-authorized `POST /accounts/{account_id}/reactivate` can change `LIQUIDATED` to `ACTIVE`. Reactivation changes only status/version and appends an event; it does not change balance, positions, pending orders, settings, credentials or history.
- Last-known quotes remain usable for valuation while stale or when the market is closed. Freshness and open-market checks remain mandatory for new orders, pending fills, manual closes and SL/TP execution.
- Readiness accepts a stale quote only when its market state is explicitly `closed`; a stale quote for an open or unknown market remains a readiness failure.

## 14. Local implementation alignment (2026-12-14)

The repository now includes:
- BiquoteDemoInstrumentProvider calling GET /api/demo/instruments/{symbol}?leverage=...
- BiquoteTickClient using the documented single-array Subscribe/Unsubscribe invocation.
- BiquoteHistoryBackfill calling the official symbol history endpoint after reconnect, limited to 1,000 records and a five-minute replay window.
- TradingRuntime connecting tick events to pending fills, SL/TP evaluation, risk evaluation and FXRateBook updates from six-character currency/asset pairs.
- AccountRegistry enforcing USD accounts, default zero starting balance, default leverage 300, zero Stop-out and Margin-call levels for new accounts, maximum 10,000,000 starting balance, 20 creations per IP per UTC day and 30-day inactivity expiry. Existing account settings are preserved.
- Admin-only account creation, per-account HMAC-key authentication, key rotation/revocation, and an account-scoped WebSocket event/valuation stream.
- API account/order/position/deal fields use the camelCase names used by the Biquote reference where practical. The local service intentionally keeps admin-protected account creation rather than exposing unauthenticated account creation.

These are local implementation claims, not a claim that the live SignalR handshake or all Biquote response/error edge cases have been verified. See docs/TEST_MATRIX.md for deterministic coverage and outstanding live gates.


## 15. Live instrument and SignalR evidence (2026-12-14)

The live instrument metadata workflow passed for all seven target instruments at leverage 100: BTCUSD, ETHUSD, UKOIL, US30, USOIL, XAGUSD and XAUUSD. All were returned as tradable, with positive contract size, valid min/max volume, positive volume step, digits and USD profit currency. Provenance was broker for BTCUSD, ETHUSD, UKOIL, US30 and USOIL; provenance was config for XAGUSD and XAUUSD. Evidence: https://github.com/heydarlouam/biquote_Trading/actions/runs/49268420318.

The live SignalR smoke passed for XAUUSD: history returned valid rows, the Python client connected, subscribed and received a real ReceiveTick event within the configured timeout. Evidence: https://github.com/heydarlouam/biquote_Trading/actions/runs/49268553842. This verifies one symbol only; all-seven simultaneous streaming and reconnect soak remain open.
