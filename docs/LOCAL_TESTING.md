# Local testing (macOS / Linux)

The repository can prepare its own isolated environment. No Supabase, Cloudflare,
Biquote demo account ID, or real-money account is required for this local demo.

## First run

From the repository root:

```bash
python3 scripts/local.py
```

This command:
- selects an installed Python 3.12+ interpreter;
- creates `.venv` if needed;
- installs the project with its market-data and API dependencies;
- creates `.env` from `.env.example` if missing;
- generates independent local admin and account-key pepper secrets without overwriting already configured secrets;
- starts the single-worker API on `127.0.0.1:8000`.

Keep the terminal open while testing. Stop the service with Ctrl+C.

## Check feed readiness

In a second terminal, from the repository root:

```bash
curl http://127.0.0.1:8000/health
curl -i http://127.0.0.1:8000/ready
```

Wait until `/ready` returns HTTP 200. It remains HTTP 503 until all configured
open/unknown-market symbols have fresh quotes. Explicitly closed markets may use a stored last-known quote for valuation. On every initial SignalR connection and reconnect, the
service also requests recent REST history in the background; live ticks continue
to be processed while that backfill runs. A history-only quote does not imply the
market is open: wait for authoritative market-state data before placing orders.

## Create a local demo account

Read the generated admin key from your local `.env` file, then run:

```bash
curl -X POST http://127.0.0.1:8000/accounts \
  -H "X-Admin-Key: YOUR_TRADING_ADMIN_KEY" \
  -H "Content-Type: application/json" \
  -d '{"balance":"10000","leverage":100}'
```

Save the returned `accountKey`; it is shown only once. Use it for authenticated
account and trading API requests:

```bash
curl http://127.0.0.1:8000/account -H "X-API-Key: YOUR_ACCOUNT_KEY"
```

## Run tests

From another terminal:

```bash
python3 scripts/test.py
```

## Important

- This is a local simulated trading ledger. Biquote supplies market data; this
  project executes demo orders locally and does not send real orders to a broker.
- Keep one service process/worker only.
- Never commit or share `.env`, account keys, or the local `data/` database.
- The configured feed symbols are BTCUSD, ETHUSD, UKOIL, US30, USOIL, XAGUSD,
  and XAUUSD. Startup still depends on Biquote metadata and network availability.
- `/health` confirms process liveness, not market-data readiness. Do not test
  order placement until `/ready` returns HTTP 200.
