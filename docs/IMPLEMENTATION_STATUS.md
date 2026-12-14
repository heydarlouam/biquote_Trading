# Implementation Status

Date: 2026-12-14
Branch: main
Milestone: Domain and valuation foundation

## Implemented
- Immutable instrument, quote and position domain objects.
- Decimal-only financial inputs; binary float inputs are rejected.
- Instrument volume bounds and step validation.
- Bid/Ask executable close-side selection.
- Explicit FX conversion inputs; no guessed currency conversion.
- Margin, floating P/L, equity, free margin and margin-level calculations.
- Stale/closed quote rejection in valuation.
- Unit tests covering domain invariants and core valuation.

## Deliberately not inferred
- Per-instrument rounding and quantization rules.
- Live FX conversion source and fallback.
- Exact margin revaluation policy for every instrument/account setting.
- Stop-out boundary and tie-break behavior.
- Atomic persistence and API behavior.

These require source-backed contract details or controlled black-box evidence before being treated as production rules.

## Validation
Run the suite:

    PYTHONPATH=src python -m unittest discover -s tests -p "test_*.py" -v

The read-only live API checks are separate and require the existing demo account input.
