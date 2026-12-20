# Email and password authentication

The multi-account service supports separate customer and administrator identities backed by the existing SQLite database.

## Portals

- Customer portal: `/` (production URL: `https://trade.tmtrustmoney.com/`)
- Administrator portal: `/admin` (production URL: `https://trade.tmtrustmoney.com/admin`)

The frontend checks the authenticated role before rendering either workspace. Customer identities cannot call administrator endpoints; administrator identities cannot call customer trading endpoints.

## Registration and login

### Customer registration

`POST /auth/register`

```json
{
  "fullName": "Example Customer",
  "email": "customer@example.com",
  "password": "at-least-10-characters"
}
```

A successful registration creates a demo trading account with the configured default balance and binds it to the new customer identity.

### Administrator registration

`POST /auth/admin/register`

```json
{
  "fullName": "Example Administrator",
  "email": "admin@example.com",
  "password": "at-least-10-characters",
  "adminKey": "<TRADING_ADMIN_KEY>"
}
```

The master key is checked only during administrator registration. After the first administrator identity is created, the legacy `X-Admin-Key` bootstrap access to administrator API routes is disabled. Administrator login then uses email and password only.

### Login

`POST /auth/login`

```json
{
  "email": "customer@example.com",
  "password": "at-least-10-characters"
}
```

The same endpoint serves both roles. The returned `user.role` identifies the portal.

## Tokens

- Access token lifetime: 15 minutes.
- Refresh token lifetime: 30 days.
- Access and refresh tokens are opaque random values; only SHA-256 token hashes are stored.
- Passwords are stored as salted scrypt hashes.
- `POST /auth/refresh` rotates both tokens and invalidates the previous session token pair.
- `POST /auth/logout` revokes the refresh session and immediately invalidates its access token.
- Protected API calls use `Authorization: Bearer <accessToken>`.
- The browser stores the session in `sessionStorage` and refreshes the access token before expiry.

## API access policy

There are no anonymous business/API endpoints. The only unauthenticated API operations are the minimum required to establish or renew a session: customer/admin registration, login, refresh, and logout. `GET /auth/me` requires a valid access token. The web shell and its static assets remain publicly served so the login screen can load; they do not expose trading data.

Customer identities are restricted to the APIs required by the three customer pages:

- Trade: authenticated account summary, quotes, instrument catalogue, and order placement.
- Positions: authenticated positions/orders reads, order edit/cancel, position SL/TP edit, close-position, and close-all.
- Trade history: authenticated history reads.

Customer identities cannot call account maintenance, account creation/deletion, balance adjustment, settings, reset/reactivation, admin audit, health, readiness, or other non-customer routes. These operations and diagnostic endpoints require an administrator identity. Role enforcement is performed in backend middleware, not only by hiding frontend navigation. Legacy account API keys are also restricted to the customer route allowlist.

The administrator workspace retains the Admin console, Account settings, Test center, and API explorer. Administrator identities cannot use customer account-bound routes.

## Other endpoints

- `GET /auth/me`: return the current identity; requires a valid access token.
- `POST /auth/logout`: revoke the refresh session.
- `GET /health` and `GET /ready`: administrator-only diagnostics.

Authentication endpoints are rate-limited to 10 requests per source IP per minute using the existing process-local limiter.

## Important deployment notes

1. Deploy the new backend and frontend together; the frontend expects these authentication endpoints.
2. Keep `TRADING_ADMIN_KEY` configured as a long random secret. It is needed for administrator registration, not routine login.
3. Existing demo accounts created before this feature do not automatically receive email/password identities. Since the current database is test data, new customer registrations can be used after deployment.
4. Email ownership verification and password-reset email flows are not implemented in this iteration.
5. The frontend keeps tokens in `sessionStorage`; a same-origin HTTPS deployment is recommended.


## Wallet destinations

- Signed-in customers can read active wallet destinations through `GET /wallets` (or `GET /api/demo/wallets`). Inactive destinations are never returned to customer identities.
- Administrator identities can read all wallet destinations, including inactive records, through the same GET endpoint.
- Creating, editing and deleting wallet destinations are administrator-only: `POST /wallets`, `PATCH /wallets/{wallet_id}`, and `DELETE /wallets/{wallet_id}`. The equivalent `/api/demo/wallets` aliases are also supported.
- These operations use the existing admin bearer session. Wallet records are stored in the project's SQLite database; no Supabase dependency is used.


Wallets are read-only reference information for customer accounts. Customers cannot create, edit, activate/deactivate or delete wallet records, and the platform does not provide customer deposit, withdrawal or transaction operations through this feature. Only administrator accounts can manage wallet records.

## Funding transactions

The transactions table is a permanent SQLite ledger for customer deposits and withdrawals. Each row snapshots the selected wallet details and customer/account identity so later wallet edits or removal cannot rewrite transaction history. Type is deposit or withdrawal; status is pending, processing, completed or rejected. There is no transaction deletion API.

Customers can list only their own transactions, submit a deposit or withdrawal, and update only the transaction hash on their own pending deposit. Deposit submission never changes Balance. An administrator completion credits the deposit only after confirming the account has no open positions.

Withdrawal submission deducts the amount immediately and stores the destination address supplied by the customer. An administrator may process or complete it; completion requires no open positions. A rejection refunds the reserved amount and is permitted only when the account has no open positions or pending orders. Ownership and status rules are enforced by the API, not only by the frontend.

Customer routes: GET /transactions, POST /transactions/deposit, POST /transactions/withdrawal, PATCH /transactions/{transaction_id}/tx-hash.

Administrator routes: GET /admin/transactions (type/status filters), PATCH /admin/transactions/{transaction_id} (status transitions).

Wallet destinations are selected from active rows in wallets; selected wallet metadata is copied into each transaction row. No Supabase dependency is used; transactions and wallet destinations are stored in the project's SQLite database.
