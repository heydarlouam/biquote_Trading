# Changelog

## 2026-12-14
- Initialized Biquote Demo Trading Python reimplementation documentation.
- Added checkbox roadmap from discovery through release.
- Added draft API/behavior specification, research register, conformance test matrix and initial ADRs.
- Recorded that runtime implementation and black-box verification have not started.

## 2026-12-14 — Discovery pass 2
- Cross-checked official Demo Trading reference, Playground inventory and published Swagger surface.
- Reviewed official SDK 0.4.0 Python/JavaScript clients, declarations, release notes and demo example.
- Documented reset, stop-field omission, closeAll, instrument conversion, stop-out and SignalR delivery semantics.
- Updated Phase 0 roadmap and conformance test matrix; live black-box tests remain pending.

## 2026-12-14 — OpenAPI verification correction
- Opened the full Swagger JSON and confirmed all Demo Trading routes and request schemas are present.
- Corrected the earlier incomplete search-snippet interpretation.
- Documented generic response-schema gaps and HTTP status conflicts between Swagger and human reference.
- Added docs/OPENAPI_REVIEW.md and linked it from README.

## 2026-12-14 — Black-box preparation
- Corrected the research register and roadmap to reflect full Swagger JSON inspection: Demo Trading paths are present.
- Added a disposable-account black-box runbook covering all Demo Trading operations, authentication, volume boundaries, execution, valuation, risk, realtime and sanitized fixtures.
- Linked the runbook from README. No account was created and no live trading mutation was executed.

## 2026-12-14 — First observed Playground fixture
- Added a sanitized user-supplied capture for POST /api/demo/accounts (HTTP 201; balance 100 USD, leverage 300, stopOutLevel 0).
- Recorded the custom account-creation case in the conformance matrix and roadmap.
- Redacted the one-time account key and account identifiers; no credential was committed.

## 2026-12-14 — Read-only live smoke harness
- Added standard-library tests for account summary, positions, orders, history, missing-key rejection and optional instrument lookup.
- Added a manual-only GitHub Actions workflow on main for the existing demo account; it performs GET requests only and does not create or mutate account state.
- Updated the black-box runbook, test matrix and roadmap. First live workflow execution remains pending.
