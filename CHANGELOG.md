# Changelog

## Unreleased — Domain foundation
- Added Decimal-safe domain models for instruments, quotes and positions.
- Added instrument volume validation and executable Bid/Ask close-side selection.
- Added pure margin, position P/L and account-metrics calculations with explicit FX conversion inputs.
- Added 13 unit tests for domain and valuation invariants; GitHub Actions passed.
- Added automatic main-branch CI for domain tests.
- Added implementation status documentation and updated the roadmap.

## 2026-12-14 — Discovery and live smoke tests
- Reviewed official Demo Trading reference, Playground inventory, Swagger/OpenAPI and SDK v0.4.0.
- Added read-only Biquote API smoke tests and a manual GitHub Actions workflow.
- First live run completed successfully: six API tests passed against the existing demo account and XAUUSD instrument lookup.
