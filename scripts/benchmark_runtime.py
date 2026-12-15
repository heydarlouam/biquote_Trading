#!/usr/bin/env python3
"""Synthetic, offline benchmark for registry-wide market-tick dispatch.

This measures Python/SQLite account discovery and per-account quote processing.
It does not connect to Biquote, model real order activity, or certify production
capacity. Run from the repository root after installing the project extras.
"""
from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from biquote_trading.domain import Quote
from biquote_trading.market_data import QuoteStore
from biquote_trading.persistence import SQLiteStateStore
from biquote_trading.registry import AccountRegistry
from biquote_trading.runtime import TradingRuntime

SYMBOLS = ("BTCUSD", "ETHUSD", "UKOIL", "US30", "USOIL", "XAGUSD", "XAUUSD")
PEPPER = "offline-benchmark-pepper-at-least-32-characters"


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * fraction)))
    return ordered[index]


def run(accounts: int, ticks_per_symbol: int) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="biquote-benchmark-") as directory:
        store = SQLiteStateStore(Path(directory) / "benchmark.sqlite3")
        registry = AccountRegistry(store, pepper=PEPPER)
        create_started = time.perf_counter()
        for _ in range(accounts):
            registry.create_account()
        create_seconds = time.perf_counter() - create_started

        quotes = QuoteStore()
        runtime = TradingRuntime(registry, SYMBOLS, quote_store=quotes)
        # Acquire leases and warm engine caches before timing steady-state dispatch.
        registry.iter_engines()
        durations_ms: list[float] = []
        base_time = datetime.now(timezone.utc)
        total_ticks = len(SYMBOLS) * ticks_per_symbol
        for index in range(total_ticks):
            symbol = SYMBOLS[index % len(SYMBOLS)]
            sequence = index // len(SYMBOLS)
            bid = Decimal("100") + Decimal(sequence) / Decimal("10000")
            quote = Quote(
                symbol, bid, bid + Decimal("0.01"),
                base_time + timedelta(milliseconds=index),
                market_state="open", stale=False,
            )
            quotes.update(quote)
            started = time.perf_counter()
            runtime._handle_quote(quote)
            durations_ms.append((time.perf_counter() - started) * 1000)

        elapsed = sum(durations_ms) / 1000
        report = {
            "mode": "synthetic_offline_no_open_positions",
            "accounts": accounts,
            "symbols": len(SYMBOLS),
            "ticks_per_symbol": ticks_per_symbol,
            "total_tick_dispatches": total_ticks,
            "account_creation_seconds": round(create_seconds, 4),
            "dispatch_elapsed_seconds": round(elapsed, 4),
            "dispatches_per_second": round(total_ticks / elapsed, 2) if elapsed else None,
            "dispatch_latency_ms": {
                "p50": round(percentile(durations_ms, 0.50), 3),
                "p95": round(percentile(durations_ms, 0.95), 3),
                "max": round(max(durations_ms, default=0.0), 3),
                "mean": round(statistics.fmean(durations_ms), 3) if durations_ms else 0.0,
            },
            "limitations": [
                "No live Biquote network or SignalR reconnect behavior",
                "No open positions, pending orders, fills, SL/TP or stop-out work",
                "Single process and one SQLite connection",
                "Synthetic quotes and local machine results only",
                "Not a production user-capacity certification",
            ],
        }
        registry.release_owned_leases()
        store.close()
        return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accounts", type=int, default=20)
    parser.add_argument("--ticks-per-symbol", type=int, default=100)
    args = parser.parse_args()
    if not 1 <= args.accounts <= 1000 or not 1 <= args.ticks_per_symbol <= 100000:
        parser.error("accounts must be 1..1000 and ticks-per-symbol 1..100000")
    print(json.dumps(run(args.accounts, args.ticks_per_symbol), indent=2))


if __name__ == "__main__":
    main()
