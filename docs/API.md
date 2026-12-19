# HTTP API — Market Quotes

## Read the latest market quotes

The service exposes the latest accepted Biquote feed snapshot through both aliases:

- `GET /quotes`
- `GET /api/demo/quotes`

Both routes require an account key in `X-API-Key` or `X-Demo-Key`. They use the same per-account authentication as the trading routes. The admin key is not accepted for this endpoint.

### Response

```json
{
  "count": 2,
  "quotes": [
    {
      "symbol": "BTCUSD",
      "bid": "90000.1",
      "ask": "90000.2",
      "timestamp": "2026-12-14T10:00:00+00:00",
      "marketState": "open",
      "stale": false
    },
    {
      "symbol": "XAUUSD",
      "bid": "2650.10",
      "ask": "2650.20",
      "timestamp": "2026-12-14T10:00:00+00:00",
      "marketState": "unknown",
      "stale": false
    }
  ]
}
```

- `bid` and `ask` are serialized as decimal strings to preserve precision.
- `timestamp` is the source timestamp attached to the accepted quote, serialized as ISO-8601.
- `marketState` is the state known to the feed adapter (`open`, `closed`, or `unknown`). History backfill does not invent an open state.
- `stale` is evaluated by `QuoteStore` at read time. A quote may remain present while marked stale.
- `count` is the number of quote records currently held by the store. The response includes available records; it does not fabricate placeholders for missing symbols.

The response is a market-data snapshot, not a trading ledger or an execution guarantee. Order placement continues to validate quote freshness and market state independently.

### Example

```bash
curl --fail-with-body \
  -H "X-API-Key: $ACCOUNT_KEY" \
  http://127.0.0.1:8000/quotes
```

Do not put account keys in URLs, logs, source control, or support messages.


## Account lifecycle status

Authenticated `GET /account` and admin-only `GET /accounts` responses include an account-level `status` field: `ACTIVE` or `LIQUIDATED`. This is separate from the API credential status.

When Stop Out is reached, the local engine closes all open positions using the last accepted executable-side Bid/Ask, cancels all pending orders, and persists the resulting deals and `account_liquidated` event in the same SQLite transaction as the account snapshot. A quote may be stale or belong to a closed market for valuation and forced settlement; normal orders, pending fills, manual closes and SL/TP execution still require a fresh quote and an open market.

Only an admin can reactivate a liquidated account:

- `POST /accounts/{account_id}/reactivate`
- `POST /api/demo/accounts/{account_id}/reactivate`

The request requires `X-Admin-Key` and no request body. It changes only account status/version and appends `account_reactivated`; balance, trade history, account settings and credentials are preserved. Repeated reactivation of an already active account returns HTTP 409.
