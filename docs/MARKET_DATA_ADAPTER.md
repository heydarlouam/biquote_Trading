# Market Data Adapter — Design and Evidence

Status: Implemented against the current official REST/SignalR contract; live hub handshake and raw payload conformance remain unverified.
Branch: main
Official reference: https://biquote.io/docs/

## Source-backed contract

- Tick hub: https://biquote.io/hubs/tick
- Client method: Subscribe(symbols: string[]), with the configured symbol list passed as one array argument.
- Unsubscribe method: Unsubscribe(symbols: string[]).
- Tick server event: ReceiveTick.
- REST history: GET https://biquote.io/api/{symbol}/history?count=1000. The documented count range is 1–1000; records are oldest first and the last record is the newest.

The current tick model includes symbol, bid, ask, mid, timestamp, marketState, stale, quoteAgeSeconds and lastQuoteAt. Source timestamps have whole-second precision and there are no sequence numbers. Reconnect therefore resubscribes and backfills recent history.

The legacy SDK documentation also described ReceiveSubscriptionState. The adapter keeps an optional handler for this event, but does not depend on it because it is not part of the current public hub contract.

## Implemented

- normalize_tick: validates symbol, Bid/Ask, timezone-aware timestamp and stale metadata.
- QuoteStore: thread-safe latest quote store with a five-minute stale/closed threshold.
- Strictly older source timestamps are rejected; equal timestamps are accepted because source timestamp precision is only one second.
- BiquoteTickClient: subscribes all symbols in one string-array invocation, unsubscribes on stop and resubscribes on reconnect.
- BiquoteHistoryBackfill: fetches up to 1,000 historical ticks, filters to the reconnect cursor and the last five minutes, and returns them oldest first.
- TradingRuntime: routes accepted quotes into pending-order fills, SL/TP checks and account risk evaluation.
- SignalR dependency is optional: pip install -e ".[market-data]".
- Default transport uses signalrcore with automatic reconnect and unlimited attempts.

## Still unverified

1. Live SignalR handshake and actual Python signalrcore interoperability.
2. Raw ReceiveTick payload fixture from a live connection.
3. Whether the public history endpoint's response envelope changes across symbols/market states; parser accepts list, ticks, items or data arrays.
4. Reconnect soak, backfill gaps beyond the 1,000-tick window and exact event ordering.
5. The legacy ReceiveSubscriptionState event is not relied on.

## Backfill behavior

The callback receives a symbol and the last stored source timestamp (or None if no quote exists). BiquoteHistoryBackfill requests the documented REST history endpoint, filters out records older than the reconnect cursor and older than five minutes, normalizes missing symbol/marketState/stale fields, and yields oldest-first mappings accepted by normalize_tick.

## Local validation

    PYTHONPATH=src python -m unittest discover -s tests -p "test_market_data.py" -v
    PYTHONPATH=src python -m unittest discover -s tests -p "test_runtime.py" -v

These tests use fake SignalR transport and injected HTTP responses. They verify the documented argument shape and local reconnect/backfill behavior; they do not prove live hub connectivity.

## Operational notes

- The tick feed is public market data; no Demo account key is sent to this hub.
- A closed market is not a current executable quote even if the last known price is present.
- The adapter does not invent local timestamps when source timestamps are absent.
- Do not use the feed as the trading ledger. It supplies market prices only.
