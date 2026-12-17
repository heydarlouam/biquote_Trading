# Market Data Adapter — Design and Evidence

Status: Live SignalR streaming for all seven target symbols on one connection and controlled restart/resubscribe with per-symbol history-backfill attempts verified on 2026-12-14. The adapter now parses batched/nested SignalR event arguments and runs history backfill after initial connect and reconnect. Unexpected network interruption and automatic-reconnect soak remain unverified.
Branch: main
Official reference: https://biquote.io/docs/

## Source-backed contract

- Tick hub: https://biquote.io/hubs/tick
- Client method: Subscribe(symbols: string[]), with the configured symbol list passed as one array argument.
- Unsubscribe method: Unsubscribe(symbols: string[]).
- Tick server event: ReceiveTick.
- REST history: GET https://biquote.io/api/{symbol}/history?count=1000. The documented count range is 1–1000; records are oldest first and the last record is the newest.

The current tick model includes symbol, bid, ask, mid, timestamp, marketState, stale, quoteAgeSeconds and lastQuoteAt. Source timestamps have whole-second precision and there are no sequence numbers. Reconnect therefore resubscribes and backfills recent history.

The legacy SDK documentation also described ReceiveSubscriptionState. Live verification observed this event as a nested array of state objects. The adapter accepts that shape (as well as a single object) and applies the reported state when a quote is already available. Execution remains fail-closed when market state is unknown.

## Implemented

- normalize_tick: validates symbol, Bid/Ask, timezone-aware timestamp and stale metadata.
- QuoteStore: thread-safe latest quote store with a five-second stale/closed threshold by default (`QUOTE_STALE_AFTER_SECONDS`). Historical backfill has a separate five-minute maximum age.
- Strictly older source timestamps are rejected; equal timestamps are accepted because source timestamp precision is only one second.
- BiquoteTickClient: subscribes all symbols in one string-array invocation, handles SignalR tuple/list wrappers and multi-tick batches, unsubscribes on stop, and resubscribes on reconnect.\n- Initial-connect and reconnect history backfills run on a daemon worker so REST history requests do not block the SignalR receive callback.
- BiquoteHistoryBackfill: fetches up to 1,000 historical ticks, filters to the reconnect cursor and the last five minutes, and returns them oldest first.
- TradingRuntime: routes accepted quotes into pending-order fills, SL/TP checks and account risk evaluation.
- SignalR dependency is optional: pip install -e ".[market-data]".
- Default transport uses signalrcore with automatic reconnect and unlimited attempts.

## Still unverified

1. Automatic reconnect after an unexpected network interruption and sustained reconnect soak.
2. Backfill gaps beyond the 1,000-tick window and exact event ordering under sustained load.
3. The live hub emitted a ReceiveSubscriptionState event with a non-object payload during the smoke test; the adapter logged and ignored it. This legacy event is not relied on.

## Backfill behavior

The callback receives a symbol and the last stored source timestamp (or None if no quote exists). BiquoteHistoryBackfill requests the documented REST history endpoint, filters out records older than the cursor and older than the configured maximum age, normalizes missing symbol and stale fields, and yields oldest-first mappings accepted by normalize_tick. It does not invent `marketState=open`: when history omits market state, the quote remains `unknown` until an authoritative live tick or subscription-state event supplies it. If a known state already exists for the symbol, backfill preserves it.

## Local validation

    PYTHONPATH=src python -m unittest discover -s tests -p "test_market_data.py" -v
    PYTHONPATH=src python -m unittest discover -s tests -p "test_runtime.py" -v

These tests use fake SignalR transport and injected HTTP responses. They verify the documented argument shape and local reconnect/backfill behavior; they do not prove live hub connectivity.

## Operational notes

- The tick feed is public market data; no Demo account key is sent to this hub.
- A closed market is not a current executable quote even if the last known price is present.
- The adapter does not invent local timestamps when source timestamps are absent.
- Do not use the feed as the trading ledger. It supplies market prices only.


## 2026-12-14 live Biquote verification
- [x] All seven target instrument metadata requests passed at leverage 100: BTCUSD, ETHUSD, UKOIL, US30, USOIL, XAGUSD, XAUUSD. All were tradable with valid contract size, volume bounds/step, digits and USD profit currency. Provenance: broker for BTCUSD/ETHUSD/UKOIL/US30/USOIL; config for XAGUSD/XAUUSD. Run: https://github.com/heydarlouam/biquote_Trading/actions/runs/49268420318.
- [x] Live Python SignalR handshake, XAUUSD subscription, ReceiveTick delivery and XAUUSD history parsing passed. Run: https://github.com/heydarlouam/biquote_Trading/actions/runs/49268553842.
- [x] Live run 4 received a Tick for each of BTCUSD, ETHUSD, UKOIL, US30, USOIL, XAGUSD and XAUUSD on one SignalR connection. A controlled stop/start exercised resubscription and called the history backfill for all seven symbols without test errors. Run: https://github.com/heydarlouam/biquote_Trading/actions/runs/49269995261.
- [ ] Unexpected network interruption/automatic reconnect soak, backfill completeness over long gaps and sustained quote freshness remain unverified.


## Browser market-data consumer

The web terminal independently connects to the same public Biquote service for selected-symbol metadata, an initial REST quote, live SignalR ticks and OHLC history. The browser connection is not proxied through the Python engine and is used only for display and chart interaction. The engine's own SignalR connection remains authoritative for simulated order execution.

Official OHLC documentation currently lists intervals `1m`, `5m`, `15m`, `30m`, `1h`, `4h` and `1d`, with up to 1,000 bars per request and optional `from`/`to` bounds. The docs describe historical bars but do not guarantee a uniform one-month retention window for every symbol; availability must be checked against the live response.
