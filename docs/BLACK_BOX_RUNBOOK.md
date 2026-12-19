# Demo Trading Black-Box Runbook

**Prepared:** 2026-12-14  
**Target:** Official Biquote Demo Trading API / Playground  
**Status:** One user-created demo account exists and its sanitized account-creation response is recorded. Read-only smoke tests are implemented; they have not yet been executed against the live API.

## Safety and evidence rules

- Continue with the existing disposable demo account. Do not create another account for the current test pass.
- The account-scoped calls use the value supplied as `X-Demo-Key`. For this project, use the existing demo account identifier/key value already issued by Playground; do not commit it to source files or fixtures.
- Do not commit raw request headers, account identifiers, or personal data. Sanitize all fixtures.
- Record every test's UTC timestamp, endpoint, sanitized request, HTTP status, response body, before/after state and related SignalR events.
- Separate DOCUMENTED expectations from OBSERVED results. A failed or unexecuted test is not a pass.
- The first automated suite is read-only. Do not add order placement, reset or delete operations to it.
- Run reset/delete tests only as separately authorized final experiments. Reset erases positions, pending orders and history; delete removes the demo account.

## Existing account and first smoke-test pass

The current account was created in the official Playground with a custom balance of 100 USD, leverage 300 and stopOutLevel 0. Its sanitized creation response is recorded in `tests/fixtures/biquote/accounts.create.custom_balance_leverage_stopout_zero.json`. Reuse this account for the current verification pass.

### Automated read-only checks

Implementation: `tests/test_demo_api_readonly.py`  
Manual GitHub Actions workflow: `.github/workflows/biquote-demo-smoke.yml`

The suite performs:
- `GET /api/demo/account` and checks core summary fields.
- `GET /api/demo/positions`.
- `GET /api/demo/orders`.
- `GET /api/demo/history`.
- `GET /api/demo/account` without `X-Demo-Key`, expecting rejection (401 or 403).
- Optional `GET /api/demo/instruments/{symbol}` when a symbol is supplied.

Run locally:

```bash
BIQUOTE_DEMO_KEY='YOUR_EXISTING_DEMO_ACCOUNT_VALUE' \
BIQUOTE_TEST_SYMBOL='XAUUSD' \
python -m unittest discover -s tests -p 'test_*.py' -v
```

Or open the repository's Actions tab, select **Biquote demo read-only smoke tests**, choose **Run workflow** on `main`, and enter the existing demo account value. The workflow is manual-only; it does not run on push or schedule. It does not create an account or mutate trading state.

A successful CI run is the first live API verification. Until that run completes, the tests remain implemented but unverified. Capture the run URL, UTC time, test outcomes and sanitized response evidence in the matrix/changelog. Do not paste the account value into committed files.

## Preparation for later mutation tests

1. Confirm the read-only baseline and instrument lookup pass.
2. Pick a currently quoting instrument and read its contract metadata first. Use its reported minVolume, volumeStep, maxVolume and digits; do not assume generic lot sizes.
3. Save a sanitized baseline of account summary, positions, pending orders and history.
4. Only then run separately reviewed order/position mutations against this disposable account.

The account-scoped calls use `X-Demo-Key`. Account creation and instrument lookup are documented exceptions.

## Endpoint execution order

| # | Operation | Path | Test coverage |
|---:|---|---|---|
| 1 | Create account | POST `/api/demo/accounts` | Defaults/custom settings; 201 and one-time key response |
| 2 | Account summary | GET `/api/demo/account` | Valid key, missing key, invalid key; baseline fields |
| 3 | Instrument terms | GET `/api/demo/instruments/{symbol}` | Known/unknown symbol; leverage query; metadata source and volume constraints |
| 4 | Create market order | POST `/api/demo/orders` | Buy/Sell executable side, response shape/status, validation |
| 5 | List positions | GET `/api/demo/positions` | Position shape and account isolation |
| 6 | Modify position | PATCH `/api/demo/positions/{id}` | Set both stops; omit one stop to characterize clearing |
| 7 | Partial/full close | POST `/api/demo/positions/{id}/close` | Valid partial volume/remainder, invalid boundaries, full close |
| 8 | Close all | POST `/api/demo/positions/close-all` | Quoting vs non-quoting market behavior |
| 9 | Create pending order | POST `/api/demo/orders` | Buy/Sell Limit and Buy/Sell Stop; trigger and margin behavior |
| 10 | List pending orders | GET `/api/demo/orders` | Response shape and ordering |
| 11 | Modify pending order | PATCH `/api/demo/orders/{id}` | Omitted price/volume preserve; omitted SL/TP clear |
| 12 | Cancel pending order | DELETE `/api/demo/orders/{id}` | State transition and event |
| 13 | History | GET `/api/demo/history` | Newest-first, limit and before cursor; close reason |
| 14 | Update account | PATCH `/api/demo/account` | Leverage/risk/name bounds; re-margining and immediate-stop-out rejection |
| 15 | Reset account | POST `/api/demo/account/reset` | Destructive reset of positions/orders/history and balance |
| 16 | Delete account | DELETE `/api/demo/account` | Human docs say 204 empty body; Swagger declares 200 |

The 15 documented operations above include the two order operations as one resource group and the four position operations as one group. Run every listed HTTP method/path separately and record its own fixture.

## Required probes

### Authentication and account isolation
- Valid, missing and malformed `X-Demo-Key`.
- Account A cannot read or mutate account B.
- Key is returned only during account creation; verify it is not exposed again by summary/list endpoints.

### Instrument and volume boundaries
For each selected symbol, derive boundaries from the live instrument response:
- minVolume, just below minVolume;
- exact volumeStep, one step off-grid;
- maxVolume, just above maxVolume;
- price precision around digits;
- unknown symbol and non-tradable symbol;
- currency conversion path present/missing.

### Execution and position lifecycle
- Market Buy uses Ask; Market Sell uses Bid.
- Buy Limit: Ask <= requested level. Sell Limit: Bid >= requested level.
- Buy Stop: Ask >= requested level. Sell Stop: Bid <= requested level.
- Pending orders reserve no margin until fill; record insufficient-margin rejection at trigger.
- Close Buy against Bid; close Sell against Ask.
- Partial close must leave a valid remainder.
- Test omitted vs explicit-null stop fields independently; do not assume they are equivalent.
- Test market-closed behavior and closeAll skipping non-quoting symbols.

### Valuation and risk
- Capture balance, equity, floating P/L, margin, free margin and margin level before and after each trade.
- Verify currency conversion, rounding and contract size per instrument.
- Verify leverage changes re-margin open positions.
- For upstream Biquote only, characterize the reported margin-call and largest-loss-first stop-out behavior; do not use those observations as the local engine policy.
- For the local engine, verify equity-only liquidation, insertion/opening-order settlement, cancellation of all pending orders and negative-balance reset only after positions are settled.

### Realtime
- Capture ReceiveTrade and ReceiveAccount payloads alongside REST state.
- Disconnect/reconnect and verify resubscription and history backfill.
- Record duplicates, out-of-order events, missing ticks and event/state consistency.
- Do not infer sequence guarantees: tick events are documented as sampled and may be dropped under load.

## Fixture record template

Create one sanitized JSON fixture per test under `tests/fixtures/biquote/`. Suggested shape:

```json
{
  "case_id": "orders.market_buy.success",
  "captured_at_utc": "REPLACE_WITH_ISO8601_UTC",
  "source": "https://api.biquote.io/playground/",
  "evidence": "OBSERVED",
  "request": {
    "method": "POST",
    "path": "/api/demo/orders",
    "headers": {
      "X-Demo-Key": "<REDACTED>"
    },
    "body": {}
  },
  "response": {
    "status": 0,
    "body": null
  },
  "state_before": null,
  "state_after": null,
  "events": [],
  "conclusion": "REPLACE_WITH_OBSERVED_RESULT"
}
```

Never use a placeholder fixture as a passing test. Replace it only with a real sanitized capture.

## Exit criteria for black-box phase

- Every documented operation has at least one successful observed fixture and relevant failure fixture.
- Destructive operations are tested only on the disposable account.
- Status-code conflicts (DELETE account and POST orders) are resolved from observed HTTP responses.
- Decimal precision, currency conversion, volume boundaries, upstream Biquote stop-out behavior, event delivery and concurrency have reproducible results. Local engine liquidation ordering is insertion/opening order by product decision.
- All unresolved behavior is listed as UNKNOWN with a concrete next experiment.
