# Research Notes and Evidence Register

**Snapshot:** 2026-12-14. Preserve provenance and distinguish facts from assumptions.

## Sources inspected
1. Biquote SDK repository: https://github.com/halitcanbaba/biquote-sdk
   - README inspected.
   - Python package entry point inspected.
   - Python package and examples directory listings inspected.
   - Version 0.4.0 (2026-11-27) and upstream tree commit c781a2cf9ce636c3f3fc0bfd43bef14fc314411f were recorded in discovery pass 2.
2. Supplied Biquote Demo Trading documentation and API descriptions.
   - Used to draft the 15-operation inventory and behavioral specification.
   - Complete current OpenAPI and Playground captures are not yet archived here.

## Evidence labels
- DOCUMENTED: explicitly stated in official/supplied docs.
- SDK: exposed by SDK method/implementation; not automatically proof of server behavior.
- OBSERVED: reproduced against reference with timestamp and sanitized fixture.
- INFERRED: plausible interpretation, not a requirement.
- UNKNOWN: insufficient evidence.

## Findings captured
- 15 Demo Trading REST operations inventoried.
- Account lifecycle, settings, orders, positions, history, instruments, margin/risk and realtime described.
- Python SDK exposes market-data and demo-trading convenience methods.
- Public SDK/docs do not reveal private server implementation.
- Numerical and concurrency behavior needs black-box experiments.

## Research queue
- [ ] Archive current OpenAPI JSON/YAML, if available.
- [ ] Save dated official Demo Trading docs.
- [x] Record SDK version 0.4.0, release date and upstream repository tree commit.
- [ ] Inspect all SDK modules, tests and examples.
- [ ] Enumerate Playground requests/responses for all 15 operations.
- [ ] Capture sanitized success and failure fixture per endpoint.
- [x] Record documented volume, price precision, leverage, SL/TP and account limits.
- [ ] Black-box verify boundary behavior and exact rejection payloads.
- [ ] Probe partial close and omitted-field behavior.
- [ ] Probe upstream Biquote stop-out ordering and tie-break (reference-only; local product decision is insertion/opening order and must not be changed).
- [x] Record documented SignalR Subscribe/Unsubscribe signature and tick-history endpoint.
- [ ] Capture live SignalR handshake, raw ReceiveTick payloads and reconnect behavior.
- [ ] Probe concurrent order/close/cancel races.
- [ ] Review Biquote and upstream provider data-use restrictions.

## Fixture requirements
Record UTC timestamp, source URL, SDK version/commit, sanitized request, response/status, before/after state, event payloads/order, evidence label and conclusion. Never store real demo keys, tokens or personal data.

## Licensing caution
Public API reachability does not imply redistribution rights. Review current Biquote and upstream provider terms before production use or exposing feed data to third parties.

## Discovery pass 2 — source evidence
- Official docs page opened: https://api.biquote.io/docs/ (page identifies itself as v1.0).
- Official Playground opened: https://api.biquote.io/playground/; its endpoint list includes all 15 Demo Trading operations and says requests run against production using a demo account opened there.
- Swagger UI: https://biquote.io/swagger/index.html. Full OAS JSON: https://biquote.io/swagger/v1/swagger.json. The complete JSON was opened and inspected on 2026-12-14 (2,681 lines); it DOES include the Demo Trading endpoints and request schemas. Earlier search-index output was incomplete and the previous apparent coverage-gap finding was withdrawn.
- Paper trading guide: https://biquote.io/guides/paper-trading-api.html.
- SDK 0.4.0 dated 2026-11-27; upstream tree commit c781a2cf9ce636c3f3fc0bfd43bef14fc314411f.
- Reviewed SDK changelog, Python README/source/pyproject, JS README/source/type declarations/package metadata, and examples/demo-trade.py.
- SDK example checks instrument terms, requests a strict fresh tick, opens with SL/TP, polls account summary, closes if still open, prints history and deletes the demo account. It is an example, not a conformance test.
- SDK repository tree contained no dedicated test directory.

### Confirmed documentation refinements
- Create account and place order: HTTP 201. Delete account: HTTP 204, no body.
- Reset wipes positions, orders and history, then restores starting balance or a supplied balance.
- Omitted price/volume on pending-order modification preserve current values; omitted stopLoss/takeProfit clear them.
- Position stop modification also clears an omitted stop field.
- closeAll closes only positions whose market is currently quoting.
- Partial close must remove a valid instrument volume and leave a valid remainder.
- Contract metadata fields include contractSize, profitCurrency, minVolume, volumeStep, maxVolume, digits, source, tradable, leverage and marginPerLot.
- Profit currency is converted to USD using a live rate; missing conversion makes the instrument non-tradable.
- SignalR ticks are sampled, bid/ask-change driven, have no sequence number and may be dropped under load. Reconnect requires resubscribe and tick-history backfill.
- The SDK TypeScript type lists a reset deal reason not included in the human reference's reason list; verify live.

## OpenAPI contract findings
- OpenAPI 3.0.1, API version v1.0, server https://biquote.io.
- Demo paths are present under /api/demo: account create/get/patch/delete/reset; orders create/list/modify/cancel; positions list/modify/close/close-all; history; instrument lookup.
- Request schemas present: CreateAccountBody, UpdateAccountBody, ResetAccountBody, PlaceOrderBody, ModifyOrderBody, ModifyPositionBody, ClosePositionBody.
- CreateAccountBody fields: balance number, leverage integer, stopOutLevel number, marginCallLevel number, name string; all nullable/optional in schema; additionalProperties false.
- PlaceOrderBody fields: symbol, side, type, volume, price, stopLoss, takeProfit, comment; volume required by type (not nullable), most others nullable; additionalProperties false.
- ModifyOrderBody: price, volume, stopLoss, takeProfit nullable; ModifyPositionBody: stopLoss/takeProfit nullable; ClosePositionBody: volume nullable; additionalProperties false.
- UpdateAccountBody: leverage, stopOutLevel, marginCallLevel, name; ResetAccountBody: balance.
- DemoAccountCreated and DemoAccountDto response shapes are defined, but most other demo operations have only generic 200 response descriptions without response content schemas.
- Swagger declares DELETE /api/demo/account as 200; human reference says 204 no body. Swagger declares POST /api/demo/orders as 200; human reference says 201. These conflicts require Playground/live verification.
- The OpenAPI document did not expose X-Demo-Key as an explicit security scheme or operation header parameter in inspected output; actual header requirement is stated in human docs/SDK and must be retained.
- Full OpenAPI JSON inspection supersedes the earlier incomplete search-index observation: all Demo Trading routes are present. Remaining OpenAPI limitation is response-schema/status/header detail, not missing paths.


## Discovery pass 3 — official market-data and account lifecycle contract

Current official documentation reviewed on 2026-12-14:
- Tick hub: https://biquote.io/hubs/tick.
- Subscribe accepts one string-array argument: Subscribe(symbols: string[]); Unsubscribe(symbols: string[]) removes the subscriptions.
- ReceiveTick is the documented tick event. ReceiveSubscriptionState is not relied on as part of the current public hub contract; the adapter retains an optional compatibility handler only.
- Tick history: GET /api/{symbol}/history?count=1..1000. Results are oldest-first and the last record is the newest.
- Instrument contract lookup: GET /api/demo/instruments/{symbol}, optionally with ?leverage=...; the endpoint returns effective contract terms and margin per lot. Reading instrument metadata does not require the demo account key.
- Account constraints: USD account currency, starting balance up to 10,000,000, at most 20 account creations per IP per UTC day, and account deletion after 30 days of inactivity.
- Market closure: no fresh quote for five minutes is treated as closed.
- Price and volume constraints are instrument-specific; pending order entry prices must be on the correct side of the current Bid/Ask, and price precision follows instrument digits.

Implementation consequence:
- SignalR subscriptions now send the complete configured symbol array in one invocation and send Unsubscribe on shutdown.
- Reconnect backfill uses the official history endpoint, caps requests at 1,000 ticks and only replays the last five minutes.
- The instrument provider fetches effective contract metadata rather than guessing contract size, digits or volume limits.
- AccountRegistry enforces USD-only accounts, the per-IP daily creation quota, inactivity expiry, hashed API keys and admin key rotation/revocation.
- TradingRuntime updates a freshness-aware FXRateBook from live six-character currency/asset pair quotes.

Still not verified by live execution: actual SignalR handshake interoperability, raw tick event fixtures, history response envelope across all symbols, and black-box order/risk boundary behavior. Deterministic local tests do not close those evidence gaps.
