# Architecture Decision Records

These are provisional constraints; create dated ADRs after design review.

## ADR-001 — Local ownership of trading state
**Status:** Accepted direction. Implement accounts, balances, orders, positions, history and execution locally. Use Biquote as market-data provider and behavioral reference, not as the account-trading backend. This keeps the ledger independently testable and owned by this project.

## ADR-002 — Evidence-labelled compatibility
**Status:** Accepted. Label each behavior DOCUMENTED, SDK, OBSERVED, INFERRED or UNKNOWN. Public docs, SDK methods and live behavior are different evidence classes. Inference is not a hard requirement without experiment or explicit approval.

## ADR-003 — Decimal financial arithmetic
**Status:** Proposed. Use decimal-safe arithmetic for prices, volume, margin and P/L. Exact scale and rounding modes must be measured per instrument and operation.

## ADR-004 — Atomic financial transitions
**Status:** Proposed. Order placement, fill, close, partial close and stop-out must commit atomically with corresponding ledger/history records. Database locking and outbox design will be decided in Phase 1.

## ADR-005 — Idempotent mutation API
**Status:** Proposed. Design safe retries and duplicate suppression. Reference idempotency semantics are unknown; local API policy may intentionally extend them.

## ADR-006 — Secret handling
**Status:** Accepted. Store only hashed account keys; keep API keys and credentials in environment/secret storage. Commit sanitized examples and .env.example only.
