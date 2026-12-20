# Web Trading Terminal

The React + TypeScript + Vite application in `web/` is a browser client for this repository's FastAPI service. It does not implement trading logic locally; order execution, validation, valuation and risk checks remain server-owned.

## Run locally

1. Start the backend from the repository root using the existing local setup.
2. In another terminal:

   ```bash
   cd web
   npm install
   cp .env.example .env 2>/dev/null || true
   npm run dev
   ```

3. Open the Vite URL (normally http://localhost:5173).
4. Set the API base URL to the backend origin. Configure `TRADING_CORS_ORIGINS` in the backend environment to include the exact browser origin, for example `http://localhost:5173`. When opening Vite from another device, include its LAN origin too (for example `http://192.168.1.127:5173`). Comma-separate exact origins; do not include paths or trailing slashes. Restart the backend after changing the value.
5. The instrument catalogue is public and loads independently of the demo account key. Quotes, account data and trading operations still require the account key. Startup does not block on Biquote instrument metadata: the API starts immediately, fetches the exact catalogue in the background, and retries transient network/TLS failures with exponential backoff. `GET /ready` remains HTTP 503 with `catalogue_loaded: false` (and a diagnostic `catalogue_error`) until exact broker metadata is available; trading remains unavailable for symbols until then. FX conversion validation is performed only after the broker catalogue has loaded, because the required profit currencies are defined by broker metadata. If a tradable instrument uses a non-USD profit currency and the configured trade/FX subscriptions do not provide a USD conversion path, the catalogue is not published and readiness remains 503 with a `BIQUOTE_FX_SYMBOLS` diagnostic.
5. Enter a demo account key to access account routes and an admin key for administrator operations. When creating an account, keep the returned `accountId` (a UUID) separate from the one-time `accountKey` (the API credential). Admin balance, rotate-key and revoke routes require the UUID `accountId`, never the demo API key.

The app reads `VITE_API_BASE_URL` at build time; its default is `http://127.0.0.1:8000`.

Backend catalogue retry timing can be tuned with `BIQUOTE_CATALOGUE_RETRY_SECONDS` (default 5 seconds) and `BIQUOTE_CATALOGUE_MAX_RETRY_SECONDS` (default 60 seconds). The existing `BIQUOTE_HTTP_TIMEOUT_SECONDS` still bounds each external metadata request. No fallback contract sizes, volume limits, digits, or other broker terms are fabricated when Biquote is unavailable.

## Run in the staging container

The Docker image builds this React application and serves it from the FastAPI
service at the same origin. In that layout the built app uses relative API paths
and derives its WebSocket URL from the current page origin; no separate frontend
service is needed. Set `TRADING_CORS_ORIGINS` to the exact HTTPS origin of the
service domain even though the API and terminal share an origin, because the
backend validates the browser WebSocket Origin against this allowlist. The
browser WebSocket must also be enabled by the hosting platform and successfully
upgrade to WSS over HTTPS.

For local development, keep using the Vite workflow above and set
`VITE_API_BASE_URL` (or the API base URL field in the terminal) to the local
backend origin.

## API coverage

The terminal uses the backend's short local route aliases; the equivalent `/api/demo` aliases remain supported by the service.

| Backend endpoint | UI |
|---|---|
| `GET /health`, `GET /ready` | Connection status and system readiness |
| `GET /instruments`, `GET /instruments/{symbol}` | Market watch, order form instrument catalogue, API explorer |
| `GET /quotes` | Market watch and order ticket reference prices |
| `GET/PATCH /account` | Overview, account details and settings |
| `POST /account/reset`, `DELETE /account` | Account settings / lifecycle actions |
| `POST /orders`, `GET /orders` | Trade ticket and PENDING rows in the unified Positions table |
| `PATCH/DELETE /orders/{order_id}` | Edit and cancel pending orders from Positions |
| `GET /positions` | OPEN rows in the unified Positions table |
| `PATCH /positions/{position_id}` | Position stop-loss / take-profit edit |
| `POST /positions/{position_id}/close`, `POST /positions/close-all` | Position close actions |
| `GET /history` | Closed trade history |
| `GET /transactions` | Customer's own deposit and withdrawal history |
| `POST /transactions/deposit` | Submit a pending deposit request |
| `POST /transactions/withdrawal` | Deduct balance and submit a withdrawal request |
| `PATCH /transactions/{transaction_id}/tx-hash` | Update a pending deposit transaction hash |
| `GET /admin/transactions` | Admin transaction queue with type and status filters |
| `PATCH /admin/transactions/{transaction_id}` | Admin processing, completion or rejection |
| `POST /ws/ticket`, `WS /ws/events` | Secure account event stream (single-use ticket) |
| `GET /accounts` | Admin-only full demo account directory, account valuation, credential activity metadata, positions, pending orders, trade history and recent events (never returns raw API keys) |\n| `POST /accounts` | Admin account creation |
| `POST /accounts/{account_id}/balance` | Admin credit / debit |
| `POST /accounts/{account_id}/rotate-key` | Admin key rotation |
| `DELETE /accounts/{account_id}` | Admin account revocation |

The API Explorer provides direct GET/POST/PATCH/DELETE access to backend routes for diagnostics. The Test Center runs a read-only smoke suite for public and authenticated GET endpoints. It deliberately does not place or close trades automatically.

## Security and deployment notes

- Keys are held in page memory only and are not written to local storage. The Demo account key field is masked by default and has an eye control to reveal or hide the entered key on demand.
- The admin key is sent only in the `X-Admin-Key` header for admin operations. This browser-side admin-key field is intended only for a trusted local development terminal; do not bundle a shared production admin key into a public frontend.
- Account keys are sent only in the `X-API-Key` header.
- WebSocket authentication uses the backend's short-lived single-use ticket; the account key is not put in the WebSocket URL.
- Use HTTPS in deployment and set an exact `TRADING_CORS_ORIGINS` allowlist. Do not expose the admin key in a public browser bundle or public-facing shared terminal.
- The backend currently does not expose an account-list endpoint; the admin UI therefore operates on an account ID supplied by the administrator rather than inventing a list API.
- Destructive operations (account reset/delete, revoke, order cancel, position close) require an explicit user action.


## Direct Biquote market workspace

The Trade tab now opens a second, browser-owned Biquote connection, independent of the Python engine feed:
- Symbol metadata: `GET https://biquote.io/api/symbols/{symbol}`.
- Initial quote: `GET https://biquote.io/api/{symbol}`.
- Live quote stream: browser SignalR connection to `https://biquote.io/hubs/tick`, subscribing only to the selected symbol. The connection explicitly sets `withCredentials: false` because this public feed does not require browser cookies or credentialed cross-origin requests; it resubscribes after automatic reconnect.
- Candlestick history: `GET https://biquote.io/api/{symbol}/ohlc?interval={interval}&limit=500`.
- Supported chart intervals: `1m`, `5m`, `15m`, `30m`, `1h`, `4h`, `1d`.
- Incoming browser ticks update the active chart candle. The React effect waits for SignalR startup/negotiation to settle before cleanup stops the connection (important under React StrictMode), and accepts both single-tick and batched `ReceiveTick` payloads. Clicking a chart price fills the order ticket with that price and switches it to a Limit order; the user must still submit the ticket. Switching the order type back to Market clears the pending price, and Market submissions omit the `price` field entirely so a chart-selected Limit price cannot leak into a Market request. The Python engine remains the sole authority for order execution and risk checks.
- Balance, Equity, Free margin and Floating P/L are also shown above the Trade workspace.

This browser connection is display/chart data only; it does not replace or bypass the engine's independent Biquote feed or quote validation.


## Positions workspace: unified positions list

The Positions page presents one unified table containing both executed positions (`GET /positions`) and unfilled pending orders (`GET /orders`). Each row has an explicit OPEN or PENDING status. Open-position rows retain live P/L, margin, SL/TP editing and close actions; pending rows retain trigger-price, volume, SL/TP editing and cancel actions. Pending rows remain distinct from executed positions for valuation and risk calculations. While Positions is active, its one-second refresh updates account valuation and both datasets; when a pending order executes, it appears as an OPEN position in the same table.

## Positions account summary and live P/L

- The Positions workspace displays Balance, Equity, Free margin and account Floating P/L in USD, matching the account valuation returned by the backend.
- Each open position displays its own floating P/L in USD, using the backend-provided `profit` value calculated from the executable side of the latest valid quote. Positive values are green and negative values are red.
- While the Positions tab is active, the browser refreshes `/account`, `/positions` and `/orders` once per second so account valuation and the unified table remain current even when no other UI event is received. The backend remains the sole source of valuation; the frontend does not recalculate trading P/L.


## Admin account directory

The Admin Console loads the complete demo-account directory from the admin-only `GET /accounts` endpoint. Each account exposes its independent trading status (`ACTIVE` or `LIQUIDATED`); credential status remains a separate field. A liquidated account can be reactivated only by an admin through `POST /accounts/{account_id}/reactivate`, which preserves balance, history and all other account data. Each account record includes its profile and risk settings, balance/equity/margin valuation, credential creation and last-use timestamps, open positions, pending orders, closed-trade history and the latest 50 account events. Raw API keys and key hashes are never included. Since only a keyed hash is stored, an existing key cannot be recovered or revealed. The account directory and account details provide a **Show key** / **Generate / show API key** action that calls the existing admin `POST /accounts/{account_id}/rotate-key` endpoint. This issues a replacement key for that specific account and immediately invalidates its previous key. The replacement is displayed in the selected account details with a Copy API key action and is held only in the current page memory; it is not persisted by the browser or server in plaintext. Confirm the rotation and securely copy/share the new key. The global Demo account key field is not silently switched when rotating another account.


## Trendo-inspired responsive terminal UI

The terminal uses a compact charcoal trading layout with a red active accent in place of the reference application's green accent. On narrow screens, workspace navigation moves to a fixed bottom bar and account/market panels stack for mobile use. The chart keeps live Biquote candles and timeframe selection. Position and pending-order edits open an in-app ticket dialog rather than browser prompts: pending orders can update trigger price, volume, stop loss and take profit; open positions can update stop loss and take profit. Empty protection fields clear the corresponding level. All changes continue through the existing FastAPI PATCH routes and backend validation; no execution or valuation logic is moved into the browser.


### Semantic status colors

Profit and loss use green for positive values and orange for negative values. Backend/connection availability and live-event connectivity use green when connected/healthy and orange when offline, reconnecting, or not ready. These semantic colors are independent of the terminal's red brand accent, which remains used for primary actions and active navigation.

## Trade commission and history

- Opening commission is USD 40 per 1.00 lot (USD 0.40 per 0.01 lot), proportional to volume. Each individual order/position is capped at 1.00 lot.
- Market orders are charged when the position opens. Pending orders are not charged when placed or edited; their commission is charged only if the order fills. Cancelled or rejected pending orders incur no commission.
- The full opening commission is deducted from Balance at entry. For partial closes, the original entry commission is allocated proportionally across each closed deal; it is not charged a second time. The final close receives any remaining rounding amount.
- Trade History shows each close as a separate deal row, including gross realized Profit, allocated Commission and Net P/L (gross Profit minus allocated Commission). Partial closes therefore create separate rows.
- Account credits/deposits have no commission: a credit of USD 100.00 adds exactly USD 100.00 to Balance. Funding adjustments remain recorded as account events, separate from closed-trade history.


## Deposits, withdrawals and transaction history

- Customer navigation has separate Deposit, Withdrawal and Transaction history sections; there is no standalone customer Wallets page.
- Active wallet destinations are fetched only when Deposit or Withdrawal is opened. Customers select an active destination as part of the relevant request and cannot edit wallet records.
- Deposit submission creates a permanent deposit transaction in pending status and does not change Balance. The customer may add or update only the transaction hash while it remains pending. An administrator completion credits Balance only after confirming there are no open positions.
- Withdrawal submission stores the selected payout network and the customer's destination address, deducts the amount from Balance immediately, and creates a pending withdrawal transaction. Rejection refunds the amount. Completing a withdrawal requires no open positions; rejecting it requires no open positions or pending orders.
- Transaction status is pending, processing, completed or rejected. The API exposes no delete operation; transaction history is retained.
- Administrators review all transactions in the Admin Console and may process, complete or reject them. The API enforces customer ownership, admin-only status changes, amount validation, active wallet selection and balance sufficiency.
- Wallet destinations remain manageable by administrators inside the Admin Console. Funding-specific balance events keep the financial ledger accurate.


