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
- Client Subscribe; tick callback ReceiveTick.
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

## 6. Risk behavior
- Margin call reportedly emits a warning and does not itself close positions.
- Stop-out reportedly closes the largest losing position first, repeating until recovery.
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
- Initial balance default $10,000; max $10,000,000.
- Leverage 1–1000, default 100.
- Stop-out 0–100, default 50.
- Margin-call level from stop-out through 1000; default 100 (or stop-out if higher).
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
