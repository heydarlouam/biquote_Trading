# Swagger/OpenAPI Review — Demo Trading

**Source:** https://biquote.io/swagger/v1/swagger.json  
**OpenAPI:** 3.0.1  
**API version:** v1.0  
**Server:** https://biquote.io  
**Review date:** 2026-12-14  
**Scope:** Demo Trading paths and schema definitions. This is an extracted review, not a byte-for-byte copy of the full upstream JSON.

## Demo route inventory in OpenAPI

| Path | Methods | OpenAPI response declaration |
|---|---|---|
| /api/demo/accounts | POST | 201 Created, DemoAccountCreated schema |
| /api/demo/account | GET, PATCH, DELETE | GET/PATCH 200; DELETE 200 |
| /api/demo/account/reset | POST | 200 |
| /api/demo/orders | POST, GET | 200 (POST conflicts with human docs' 201) |
| /api/demo/orders/{id} | PATCH, DELETE | 200 |
| /api/demo/positions | GET | 200 |
| /api/demo/positions/{id} | PATCH | 200 |
| /api/demo/positions/{id}/close | POST | 200 |
| /api/demo/positions/close-all | POST | 200 |
| /api/demo/history | GET | 200 |
| /api/demo/instruments/{symbol} | GET | 200 |

## Request schemas

| Schema | Fields | Notes |
|---|---|---|
| CreateAccountBody | balance, leverage, stopOutLevel, marginCallLevel, name | All optional/nullable in schema; additionalProperties false |
| UpdateAccountBody | leverage, stopOutLevel, marginCallLevel, name | Optional/nullable; additionalProperties false |
| ResetAccountBody | balance | Optional/nullable; additionalProperties false |
| PlaceOrderBody | symbol, side, type, volume, price, stopLoss, takeProfit, comment | volume is number; remaining fields nullable; additionalProperties false |
| ModifyOrderBody | price, volume, stopLoss, takeProfit | Nullable; additionalProperties false |
| ModifyPositionBody | stopLoss, takeProfit | Nullable; additionalProperties false |
| ClosePositionBody | volume | Nullable; additionalProperties false |

## Response schema coverage

- DemoAccountCreated is defined with accountId, accountKey, note and account.
- DemoAccountDto is defined with id, name, currency, balance, equity, margin, freeMargin, marginLevel, floatingProfit, leverage, stopOutLevel, marginCallLevel, openPositions, pendingOrders and createdAt.
- Most remaining Demo operations declare only a generic 200 response and no response content schema. Do not treat this as proof of empty responses; use the human reference, SDK declarations and Playground fixtures.

## Contract discrepancies requiring live verification

1. DELETE /api/demo/account: human reference says 204 with no body; Swagger declares 200.
2. POST /api/demo/orders: human reference says 201; Swagger declares 200.
3. Human docs say Demo endpoints require X-Demo-Key except account creation and instrument lookup. The inspected OpenAPI does not declare X-Demo-Key as a security scheme or operation header parameter.
4. Python SDK and TypeScript definitions describe result shapes, but SDK wrappers do not prove exact server status codes or all optional/null semantics.

## Engineering rule
Treat the OpenAPI schemas as structural input, human docs as behavioral guidance, SDK as a client compatibility reference, and live Playground fixtures as the arbiter for unresolved conflicts. Preserve the source and date with each fixture.


## Local compatibility routes

The local FastAPI service exposes the reference route family under `/api/demo` in addition to short local aliases:
- `/api/demo/accounts` (admin-key protected locally; creation is intentionally not public)
- `/api/demo/account`, `/api/demo/account/reset`
- `/api/demo/instruments/{symbol}` (public read)
- `/api/demo/orders`, `/api/demo/orders/{id}`
- `/api/demo/positions`, `/api/demo/positions/{id}`, `/api/demo/positions/{id}/close`, `/api/demo/positions/close-all`
- `/api/demo/history`
- `POST /api/demo/ws/ticket` for one-time, 30-second browser WebSocket credentials; connect using `/api/demo/ws/events?ticket=...`.

Both `X-API-Key` and the Biquote-style `X-Demo-Key` are accepted for account-scoped requests. Decimal strings and numeric JSON values are accepted; strings are recommended by clients that need exact decimal representation. Admin-only local key rotation and account deletion are available under `/api/demo/accounts/{accountId}`.

This is route/field compatibility, not a claim that every response edge case, undocumented status code or live Biquote SignalR behavior is identical.
