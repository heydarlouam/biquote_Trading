#!/usr/bin/env python3
"""Measure SQLite commit cost as the durable idempotency set grows.

Offline microbenchmark only: one process, one SQLite connection, synthetic
records, no Biquote network, no concurrent writers, and no open-position math.
"""
from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
from pathlib import Path

from biquote_trading.persistence import SQLiteStateStore


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, round((len(ordered) - 1) * fraction))
    return ordered[index]


def measure(record_count: int, iterations: int) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="biquote-persistence-bench-") as directory:
        store = SQLiteStateStore(Path(directory) / "bench.sqlite3")
        account_id = f"bench-{record_count}"
        records = {
            f"key-{index}": {"kind": "position", "position_id": f"position-{index}"}
            for index in range(record_count)
        }
        snapshot = {"account": {"version": 0}, "positions": [], "_idempotency_delta": records}
        store.save_snapshot(account_id, snapshot, expected_sequence=0)
        durations_ms: list[float] = []
        for sequence in range(1, iterations + 1):
            snapshot["account"]["version"] = sequence
            new_key = f"new-key-{sequence}"
            snapshot["_idempotency_delta"] = {
                new_key: {"kind": "position", "position_id": f"new-position-{sequence}"}
            }
            event = {
                "sequence": sequence,
                "event_type": "benchmark_commit",
                "occurred_at": "2026-01-01T00:00:00+00:00",
                "aggregate_id": account_id,
                "payload": {"sequence": sequence},
            }
            started = time.perf_counter()
            store.commit(account_id, snapshot, event, expected_sequence=sequence - 1)
            durations_ms.append((time.perf_counter() - started) * 1000)
        store.close()
        return {
            "idempotency_records": record_count,
            "iterations": iterations,
            "commit_ms": {
                "p50": round(percentile(durations_ms, 0.50), 3),
                "p95": round(percentile(durations_ms, 0.95), 3),
                "max": round(max(durations_ms), 3),
                "mean": round(statistics.fmean(durations_ms), 3),
            },
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument("--record-counts", default="0,50,200,600")
    args = parser.parse_args()
    counts = [int(value) for value in args.record_counts.split(",")]
    if args.iterations < 5 or not counts or any(value < 0 or value > 5000 for value in counts):
        parser.error("iterations must be >=5 and record counts must be 0..5000")
    print(json.dumps({
        "mode": "sqlite_single_process_synthetic_commit_microbenchmark",
        "limitations": [
            "No live Biquote feed or multi-process writers",
            "Synthetic idempotency descriptors and one SQLite connection",
            "Measures commit and incremental durable idempotency insert cost, not full trading throughput",
            "Results are specific to the GitHub runner hardware",
        ],
        "results": [measure(count, args.iterations) for count in counts],
    }, indent=2))


if __name__ == "__main__":
    main()
