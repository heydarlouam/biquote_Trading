# Research Notes and Evidence Register

**Snapshot:** 2026-12-14. Preserve provenance and distinguish facts from assumptions.

## Sources inspected
1. Biquote SDK repository: https://github.com/halitcanbaba/biquote-sdk
   - README inspected.
   - Python package entry point inspected.
   - Python package and examples directory listings inspected.
   - Exact release/version, full source/test coverage and commit are not yet recorded.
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
- [ ] Record exact PyPI SDK version, metadata and repository commit.
- [ ] Inspect all SDK modules, tests and examples.
- [ ] Enumerate Playground requests/responses for all 15 operations.
- [ ] Capture sanitized success and failure fixture per endpoint.
- [ ] Probe volume, price, leverage, SL/TP and account limits.
- [ ] Probe partial close and omitted-field behavior.
- [ ] Probe stop-out ordering and tie-break.
- [ ] Capture all SignalR event payloads and reconnect behavior.
- [ ] Probe concurrent order/close/cancel races.
- [ ] Review Biquote and upstream provider data-use restrictions.

## Fixture requirements
Record UTC timestamp, source URL, SDK version/commit, sanitized request, response/status, before/after state, event payloads/order, evidence label and conclusion. Never store real demo keys, tokens or personal data.

## Licensing caution
Public API reachability does not imply redistribution rights. Review current Biquote and upstream provider terms before production use or exposing feed data to third parties.
