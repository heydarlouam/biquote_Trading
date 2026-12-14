from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path
import tempfile
import unittest

from biquote_trading.accounts import TradingAccount
from biquote_trading.domain import Instrument, Quote, Side
from biquote_trading.engine import TradingEngine
from biquote_trading.orders import OrderRequest, OrderType
from biquote_trading.persistence import SQLiteStateStore


def quote(bid="2000", ask="2001"):
    return Quote("XAUUSD", D(bid), D(ask), datetime.now(timezone.utc))


def request():
    instrument = Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2)
    return OrderRequest(instrument, Side.BUY, OrderType.MARKET, D("0.1"))


class SQLitePersistenceTests(unittest.TestCase):
    def test_snapshot_events_history_and_idempotency_survive_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "engine.sqlite3"
            account_id = "account-test-001"
            store = SQLiteStateStore(path)
            account = TradingAccount(D("1000"), account_id=account_id)
            engine = TradingEngine(account, store=store)
            opened = engine.place_order(request(), {"XAUUSD": quote()}, idempotency_key="place-1")
            closed = engine.close(opened.position_id, quote("2010", "2011"), idempotency_key="close-1")
            expected_balance = account.balance
            store.close()

            reopened_store = SQLiteStateStore(path)
            recovered_account = TradingAccount(D("0"), account_id=account_id)
            recovered = TradingEngine(recovered_account, store=reopened_store)
            self.assertEqual(recovered_account.balance, expected_balance)
            self.assertEqual(len(recovered.positions), 0)
            self.assertEqual(len(recovered.history), 1)
            self.assertEqual(recovered.history[0].deal_id, closed.deal_id)
            self.assertEqual(len(recovered.events), 2)
            self.assertEqual(recovered.place_order(request(), {"XAUUSD": quote()}, idempotency_key="place-1").position_id, opened.position_id)
            self.assertEqual(recovered.close(opened.position_id, quote("2010", "2011"),
                                             idempotency_key="close-1"), closed)
            self.assertEqual(recovered_account.balance, expected_balance)
            self.assertEqual(recovered_account.initial_balance, D("1000"))
            recovered.reset()
            self.assertEqual(recovered_account.balance, D("1000"))
            reopened_store.close()

    def test_snapshot_is_written_atomically_with_event(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStateStore(Path(directory) / "state.sqlite3")
            account = TradingAccount(D("500"), account_id="atomic-account")
            engine = TradingEngine(account, store=store)
            engine.place_order(request(), {"XAUUSD": quote()})
            snapshot = store.load_snapshot("atomic-account")
            events = store.load_events("atomic-account")
            self.assertEqual(snapshot["account"]["balance"], "500")
            self.assertEqual(len(snapshot["positions"]), 1)
            self.assertEqual(len(events), 1)
            store.close()


    def test_engine_fails_closed_after_store_commit_failure(self):
        class BrokenStore:
            def load_snapshot(self, _account_id):
                return None
            def load_events(self, _account_id):
                return ()
            def commit(self, *_args):
                raise OSError("disk unavailable")
            def save_snapshot(self, *_args):
                raise OSError("disk unavailable")

        engine = TradingEngine(TradingAccount(D("1000")), store=BrokenStore())
        with self.assertRaises(OSError):
            engine.place_order(request(), {"XAUUSD": quote()})
        with self.assertRaises(RuntimeError):
            engine.place_order(request(), {"XAUUSD": quote()})


if __name__ == "__main__":
    unittest.main()
