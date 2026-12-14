# Market Data Adapter — Design and Evidence

**Status:** Implemented with mocked transport tests; live SignalR handshake and payload conformance remain unverified.  
**Branch:** main  
**Biquote SDK reference:** 0.4.0, upstream commit `c781a2cf9ce636c3f3fc0bfd43bef14fc314411f`.

## Source-backed contract

The project specification records the Biquote tick hub as `https://biquote.io/hubs/tick`. The documented client method is `Subscribe`; documented server events are:
- `ReceiveTick`
- `ReceiveSubscriptionState`

The SDK changelog states that a new subscription is seeded with the last known quote and a subscription-state event indicating `open`, `closed` or `unknown`. Tick updates are emitted when Bid or Ask changes, are sampled, can arrive multiple times per second, and have whole-second timestamp precision. The feed has no sequence numbers; updates can be dropped under load. Reconnect requires resubscription and a short history backfill.

The SDK's REST `BiquoteTick` shape includes `symbol`, `bid`, `ask`, `mid`, `timestamp`, `marketState`, `stale`, `quoteAgeSeconds` and `lastQuoteAt`. The SignalR event payload is expected to share the tick fields, but a captured SignalR payload fixture is not yet available.

## Implemented

- `normalize_tick`: validates symbol, Bid/Ask, timezone-aware timestamp and stale metadata.
- `QuoteStore`: thread-safe latest quote store with dynamic stale checks.
- Strictly older source timestamps are rejected; equal timestamps are accepted because source timestamp precision is only one second.
- Subscription-state events update the stored quote's market state.
- `BiquoteTickClient`: registers handlers, subscribes configured symbols, resubscribes on reconnect and supports an injected backfill callback.
- SignalR dependency is optional: `pip install -e ".[market-data]"`.
- Default transport uses `signalrcore` with automatic reconnect. Reconnect is configured with unlimited attempts; each open event resends subscriptions.

## Explicitly unresolved / not guessed

1. The exact SignalR `Subscribe` argument contract has not been captured from a live hub. The implementation currently invokes `Subscribe(symbol)` once per configured symbol; treat this as an integration assumption until verified.
2. The exact `ReceiveTick` and `ReceiveSubscriptionState` payloads have not been archived from a live connection.
3. The REST tick-history/backfill route is not identified in the captured specification. No endpoint is hardcoded; inject a `backfill(symbol, since)` callback returning normalized tick-shaped mappings.
4. No live SignalR integration test has been run from CI yet.

## Backfill callback contract

The callback receives a symbol and the last stored source timestamp (or `None` if no quote exists). It yields mappings accepted by `normalize_tick`. Returned older ticks are naturally discarded by the same ordering guard; equal-second ticks are accepted.

## Local validation

```bash
PYTHONPATH=src python -m unittest discover -s tests -p "test_market_data.py" -v
```

These tests use a fake SignalR transport and prove local normalization, stale handling, out-of-order protection, subscription setup, reconnect resubscription and callback backfill wiring. They do not prove that the remote hub accepts the inferred one-symbol Subscribe argument.

## Operational notes

- The tick feed is public market data; no Demo account key is sent to this hub.
- A closed market is not a current executable quote even if the last known price is present.
- The adapter does not invent local timestamps when source timestamps are absent.
- Do not use the feed as the trading ledger. It supplies market prices only.
