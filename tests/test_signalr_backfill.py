from threading import Event
import time
import unittest

from biquote_trading.signalr import BiquoteTickClient


class FlakyBackfill:
    def __init__(self, failures):
        self.failures = failures
        self.calls = 0

    def __call__(self, symbol, since):
        self.calls += 1
        if self.calls <= self.failures:
            raise TimeoutError("history response timed out")
        return ()


class AlwaysFailBackfill:
    def __init__(self):
        self.calls = 0
        self.called = Event()

    def __call__(self, symbol, since):
        self.calls += 1
        self.called.set()
        raise TimeoutError("history response timed out")


class BiquoteBackfillRecoveryTests(unittest.TestCase):
    def test_failed_symbol_is_retried_until_history_recovers(self):
        backfill = FlakyBackfill(failures=2)
        client = BiquoteTickClient(
            ("XAGUSD",),
            backfill=backfill,
            backfill_retry_attempts=2,
            backfill_retry_seconds=0.001,
            backfill_retry_max_seconds=0.002,
        )

        client._start_backfill()
        worker = client._backfill_thread
        worker.join(timeout=2)

        self.assertFalse(worker.is_alive())
        self.assertEqual(backfill.calls, 3)
        status = client.backfill_status()
        self.assertEqual(status["pending_symbols"], [])
        self.assertEqual(status["symbols"]["XAGUSD"]["state"], "complete")
        self.assertIsNone(status["symbols"]["XAGUSD"]["last_error"])

    def test_unavailable_symbol_remains_pending_and_can_be_stopped(self):
        backfill = AlwaysFailBackfill()
        client = BiquoteTickClient(
            ("XAGUSD",),
            backfill=backfill,
            backfill_retry_attempts=2,
            backfill_retry_seconds=1,
            backfill_retry_max_seconds=1,
        )

        client._start_backfill()
        deadline = time.monotonic() + 2
        while backfill.calls < 2 and time.monotonic() < deadline:
            time.sleep(0.005)

        status = client.backfill_status()
        self.assertEqual(status["pending_symbols"], ["XAGUSD"])
        self.assertEqual(status["symbols"]["XAGUSD"]["state"], "pending")
        self.assertIn("TimeoutError", status["symbols"]["XAGUSD"]["last_error"])

        client._backfill_stop.set()
        client._backfill_thread.join(timeout=2)
        self.assertFalse(client._backfill_thread.is_alive())


if __name__ == "__main__":
    unittest.main()
