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

## Other endpoints

- `GET /auth/me`: return the current identity.
- `POST /auth/logout`: revoke the refresh session.
- Customer trading routes resolve the customer identity to its linked account.
- Administrator routes require an administrator identity.

Authentication endpoints are rate-limited to 10 requests per source IP per minute using the existing process-local limiter.

## Important deployment notes

1. Deploy the new backend and frontend together; the frontend expects these authentication endpoints.
2. Keep `TRADING_ADMIN_KEY` configured as a long random secret. It is needed for administrator registration, not routine login.
3. Existing demo accounts created before this feature do not automatically receive email/password identities. Since the current database is test data, new customer registrations can be used after deployment.
4. Email ownership verification and password-reset email flows are not implemented in this iteration.
5. The frontend keeps tokens in `sessionStorage`; a same-origin HTTPS deployment is recommended.
