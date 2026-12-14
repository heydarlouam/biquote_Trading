# Project Roadmap and Progress

**Status date:** 2026-12-14 | **Current phase:** 0 — discovery/specification  
Checkboxes are completed only when acceptance criteria and evidence are recorded.

| Phase | Status | Exit condition |
|---|---|---|
| 0 Discovery/specification | In progress | Current API contract inventoried; unknowns and experiments documented |
| 1 Architecture/data model | Not started | Schema, invariants and architecture approved |
| 2 Market-data adapter | Not started | REST/SignalR tested for reconnect and stale data |
| 3 Accounts | Not started | Lifecycle, auth, settings, reset/delete tested |
| 4 Instruments/valuation | Not started | Contract terms, margin, P/L and conversion verified |
| 5 Orders/execution | Not started | All order types pass conformance |
| 6 Positions/lifecycle | Not started | Modify, partial/full close, SL/TP and history pass |
| 7 Risk/stop-out | Not started | Margin call, stop-out and negative balance verified |
| 8 Realtime | Not started | Events, reconnect and replay tested |
| 9 API compatibility | Not started | Endpoint, payload, status and error contract covered |
| 10 Hardening/release | Not started | Security, load, resilience, CI, backup and docs gates pass |

## Phase 0 — Discovery
- [x] Capture supplied Biquote Demo Trading documentation.
- [x] Inventory 15 documented REST operations.
- [x] Inventory account, order, position, history, instrument and realtime features.
- [x] Identify Python SDK and inspect public method surface.
- [x] Record initial rules, limits and error codes.
- [ ] Commit a byte-for-byte dated OpenAPI JSON snapshot to docs/reference/ (live source inspected; archival file still pending).
- [x] Inspect SDK release notes, Python client, JavaScript client/types and demo-trade example.
- [x] Inspect official Demo Trading reference and Playground endpoint inventory.
- [x] Record SDK 0.4.0 and upstream tree commit c781a2cf9ce636c3f3fc0bfd43bef14fc314411f.
- [x] Inspect the full Swagger JSON and confirm Demo Trading routes/schemas are present; correct the earlier search-index interpretation.
- [ ] Capture sanitized success/error fixtures for every endpoint from live Playground runs.
- [x] Record one user-supplied observed account-creation response (HTTP 201) as a sanitized fixture; account key and identifiers redacted.
- [x] Distinguish human API reference/Playground Demo Trading routes from the public Swagger OAS surface.
- [x] Prepare a disposable-account black-box runbook with endpoint order, safety rules, probes and fixture schema.
- [x] Add an automated read-only API smoke suite and manual GitHub Actions workflow for the existing demo account; first live workflow run and evidence review pending.
- [ ] Verify precision, rounding and currency conversion.
- [ ] Verify validation boundaries and concurrency/event ordering.
- [ ] Verify inactivity expiry and account/IP limits.
- [ ] Record all unknowns and reproducible experiments.

**Phase 0 exit:** Every endpoint has request/response/status/error/side-effect notes; every behavior has an evidence label; unknowns have experiments; no inference is silently treated as fact.

## Phase 1 — Architecture/data
- [ ] Define service boundaries and dependency direction.
- [ ] Define database schema and migrations.
- [ ] Define account, instrument, quote, order, position, history and event models.
- [ ] Define Decimal scales and rounding.
- [ ] Define transaction boundaries, locks and isolation.
- [ ] Define idempotency, retries and event outbox.
- [ ] Define API versioning; write ADRs; review threat model.

## Phase 2 — Market data
- [ ] REST client with timeouts, retries and rate-limit handling.
- [ ] SignalR connection and ReceiveTick parser.
- [ ] Subscribe/Unsubscribe and reconnect resubscription.
- [ ] Quote validation, source timestamps and stale/closed state.
- [ ] Gap detection/backfill and deterministic fake feed.
- [ ] Metrics, logs and health checks.

## Phase 3 — Accounts
- [ ] Create account and one-time key; store only key hash.
- [ ] Account-scoped authentication and summary.
- [ ] Update settings, reset and delete.
- [ ] Enforce lifecycle/limits and test account isolation.

## Phase 4 — Instruments/valuation
- [ ] Catalogue, contract size, currencies and volume constraints.
- [ ] Margin and P/L calculations.
- [ ] Currency conversion and missing-path behavior.
- [ ] Metadata source precedence; precision/rounding tests.

## Phase 5 — Orders/execution
- [ ] Market Buy/Sell and four pending order types.
- [ ] Price-side, volume and SL/TP validation.
- [ ] Pending list/modify/cancel and trigger fills.
- [ ] Insufficient-margin rejection at trigger.
- [ ] Atomicity, idempotency and account limits.

## Phase 6 — Positions
- [ ] Position creation and opposite-side behavior.
- [ ] Mark-to-market valuation and list/modify.
- [ ] Full/partial close and close-all semantics.
- [ ] SL/TP processing, history, pagination and close reasons.

## Phase 7 — Risk
- [ ] Balance/equity/P&L/margin/free margin/margin level.
- [ ] Margin-call threshold and event.
- [ ] Stop-out selection, iterations and recovery.
- [ ] Negative balance protection and edge cases.

## Phase 8 — Realtime
- [ ] Account subscription and ReceiveTrade/ReceiveAccount contracts.
- [ ] Publish only after committed state changes.
- [ ] Event IDs, ordering, replay, duplicates and reconnect tests.

## Phase 9 — API compatibility
- [ ] Implement all 15 documented operations.
- [ ] Match payloads, defaults, status codes, errors and pagination.
- [ ] Contract tests for every endpoint; document deviations.

## Phase 10 — Release
- [ ] AuthZ, rate limits and abuse controls.
- [ ] Load/soak/fault-recovery tests.
- [ ] Backup/restore, CI, deployment and runbooks.
- [ ] Compatibility report and known limitations.

## Work log
- 2026-12-14 — Initial discovery summary and documentation structure.
- 2026-12-14 — Reviewed official Demo Trading reference, Playground inventory, SDK v0.4.0 release notes, Python/JavaScript client implementations and types, and demo-trade example. Runtime implementation and live black-box verification remain pending.
- 2026-12-14 — Opened the complete live Swagger JSON (2,681 lines); confirmed Demo Trading paths and request schemas are present. Corrected the earlier search-snippet interpretation. Remaining Phase 0 work is raw snapshot archival and live fixture/behavior capture.
- 2026-12-14 — Added docs/BLACK_BOX_RUNBOOK.md with a disposable-account procedure, all Demo Trading operations, boundary/risk/realtime probes and a sanitized fixture format. A user-created demo account was subsequently captured; no live trading mutation was performed.
- 2026-12-14 — Added a standard-library read-only API smoke suite and a manual GitHub Actions workflow targeting the existing demo account. Tests are implemented but awaiting the first live run; no account mutations are part of this workflow.

**Workflow:** after each reviewed section, update checkboxes/evidence/CHANGELOG, then commit and push. Code written without passing tests is not completion.
