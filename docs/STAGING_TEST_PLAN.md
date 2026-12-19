# Staging / Pre-production Test Plan

## Goal and boundary

This environment exists only to validate the demo trading system before any real-user launch. It is not a public trading product and it must never route real orders or hold real funds.

- Biquote supplies live market data and instrument metadata.
- This project owns demo accounts, virtual balances, orders, positions, execution, risk checks and history in SQLite.
- All trading activity is simulated locally.
- Keep one Docker service, one process/worker and one replica.
- Do not add Supabase, Redis, a separate database service or horizontal replicas for this stage.

## Target topology

- One Docker image built from the repository's `main` branch.
- The image contains the Python FastAPI engine and the built React web terminal.
- FastAPI serves the terminal and API from the same origin; the browser WebSocket uses that same origin.
- SQLite file: `/app/data/trading.sqlite3`.
- Persistent volume mount: `/app/data`.
- Container port: `8000`.
- Outbound HTTPS and SignalR connectivity to `biquote.io` are required.
- The service must stay running continuously; it is not a scheduled job.

## Runtime configuration

Required secrets:
- `TRADING_ADMIN_KEY`: at least 24 random characters.
- `ACCOUNT_KEY_PEPPER`: a separate secret of at least 32 characters.

Required / recommended settings:
- `BIQUOTE_SYMBOLS=BTCUSD,ETHUSD,UKOIL,US30,USOIL,XAGUSD,XAUUSD`
- `BIQUOTE_BASE_URL=https://biquote.io`
- `BIQUOTE_TICK_HUB_URL=https://biquote.io/hubs/tick`
- `TRADING_DATABASE_PATH=/app/data/trading.sqlite3`
- `TRADING_HOST=0.0.0.0`
- `TRADING_PORT=8000`
- `TRADING_LOG_LEVEL=INFO`
- `QUOTE_STALE_AFTER_SECONDS=5`
- `TRADING_CORS_ORIGINS`: configure the exact browser origin, including when the terminal is served from the same origin (for example `https://trading.example.com`). The API's WebSocket Origin check requires this allowlist; do not use wildcards, paths or trailing slashes.
- `TRADING_TRUSTED_PROXY_CIDRS`: leave empty unless the platform's immediate proxy source CIDRs are known and verified. Never trust arbitrary forwarded headers or broad public ranges.

Do not put secrets in GitHub files, Docker build arguments, frontend variables, or browser code. Configure them as Runflare runtime secrets/environment variables.

## Runflare configuration checklist

- [ ] Build/deploy the Dockerfile from `main`.
- [ ] Expose container port `8000`.
- [ ] Attach a persistent volume to exactly `/app/data`.
- [ ] Confirm the volume is retained across restart and redeploy.
- [ ] Configure the two required secrets and the runtime settings above.
- [ ] Enable WebSocket support for the service domain.
- [ ] Keep replicas/instances at exactly one.
- [ ] Configure platform health checking against `/health`.
- [ ] Use HTTPS for browser access; verify the browser WebSocket upgrades to WSS.
- [ ] Confirm outbound HTTPS and SignalR access to Biquote from the selected region.

## Acceptance tests

### A. Container and web terminal
- [ ] Container builds successfully from a clean checkout.
- [ ] `GET /` serves the React terminal HTML.
- [ ] Referenced `/assets/*` files load successfully.
- [ ] The terminal uses same-origin HTTP and WebSocket endpoints; no localhost URL is embedded in the deployed build.
- [ ] `GET /health` returns HTTP 200.

### B. Market-data readiness
- [ ] `GET /ready` initially reports not-ready until the instrument catalogue, SignalR connection, subscriptions and fresh quotes are available.
- [ ] All seven configured symbols become fresh and visible.
- [ ] A real tick updates the quote snapshot and account valuation.
- [ ] A stale or disconnected feed makes readiness fail rather than allowing execution against stale prices.
- [ ] An unexpected network interruption is followed by reconnect, resubscription and history backfill; readiness returns only after fresh quotes recover.

### C. Demo account and access control
- [ ] Admin key can create a demo account and assign a virtual starting balance.
- [ ] The account API key is shown once; only its HMAC hash is stored.
- [ ] Missing/invalid account keys cannot access private account/trading routes.
- [ ] Missing/invalid admin key cannot create, list, adjust, rotate or revoke accounts.
- [ ] Credit/debit, key rotation and account revocation behave as expected.
- [ ] No credential appears in application logs or browser network URLs.

### D. Trading lifecycle
- [ ] Market Buy executes using Ask; Market Sell executes using Bid.
- [ ] Buy/Sell Limit and Stop orders trigger on the correct executable quote side.
- [ ] Pending orders can be modified and cancelled.
- [ ] Positions can be modified, partially closed and fully closed.
- [ ] Stop Loss / Take Profit are evaluated with the documented priority.
- [ ] Balance, floating P/L, equity, used/free margin and margin level update correctly.
- [ ] Margin Call is alert-only (no close, cancellation or order blocking); local liquidation occurs only at equity <= 0, closes all positions in insertion/opening order, cancels pending orders and applies negative-balance reset after settlement.
- [ ] Closed deals and reasons appear in history.
- [ ] Repeating a mutation with the same idempotency key does not duplicate the trade.

### E. WebSocket and recovery
- [ ] Browser obtains a one-time WebSocket ticket using its account key.
- [ ] WebSocket connects over WSS and receives account updates/events.
- [ ] Reconnect resumes from the last event sequence without duplicate or missing events.
- [ ] Restarting the service preserves accounts, credentials, positions, orders, history and event sequence.
- [ ] Redeploying the container preserves the same data when the persistent volume remains attached.
- [ ] A deliberate backup can be restored and the restored service passes health/readiness and account checks.

## Explicit non-goals for this stage

- Real-money deposits, withdrawals or broker order routing.
- Public user onboarding or public account creation.
- Multiple service replicas or multiple Uvicorn workers.
- Capacity claims for a production user population.
- Production-grade observability, external alerting and full abuse/rate-limit coverage.
- Unattended production backup guarantees until backup/restore is implemented and exercised.

## Exit criteria

The project is ready for controlled server testing only after the container/web terminal checks, all seven-symbol live feed checks, demo account access-control checks, core trading lifecycle, WebSocket checks and persistent-volume restart/redeploy recovery have passed. A green CI run alone is not sufficient; the live Runflare checks must also be recorded.
