from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from biquote_trading.catalogue import InstrumentMetadata
from biquote_trading.domain import Instrument
from biquote_trading.runtime import TradingRuntime
from biquote_trading.service import create_service


SYMBOLS = ("BTCUSD", "ETHUSD", "UKOIL", "US30", "USOIL", "XAGUSD", "XAUUSD")
ADMIN_KEY = "end-to-end-admin-key-with-at-least-24-chars"
PEPPER = "end-to-end-account-pepper-with-at-least-32-characters"


class FakeProvider:
    """Deterministic contract metadata; this test does not claim live Biquote conformance."""

    def fetch_many(self, symbols, *, leverage):
        return tuple(
            InstrumentMetadata(
                Instrument(symbol, D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2),
                "test-fixture",
                True,
                leverage,
            )
            for symbol in symbols
        )


class FakeSignalRConnection:
    def __init__(self):
        self.handlers = {}
        self.open_handlers = []
        self.sent = []
        self.started = False
        # Keep fixture ticks ordered without placing their source timestamps
        # in the future (future quotes are correctly rejected by QuoteStore).
        self.timestamp_origin = datetime.now(timezone.utc) - timedelta(seconds=60)

    def on(self, name, callback):
        self.handlers[name] = callback

    def on_open(self, callback):
        self.open_handlers.append(callback)

    def on_close(self, callback):
        pass

    def on_error(self, callback):
        pass

    def start(self):
        self.started = True
        for callback in self.open_handlers:
            callback()

    def stop(self):
        self.started = False

    def send(self, method, args):
        self.sent.append((method, args))

    def emit_tick(self, symbol, bid, ask, sequence):
        timestamp = (self.timestamp_origin + timedelta(seconds=sequence)).isoformat()
        self.handlers["ReceiveTick"]([{
            "symbol": symbol,
            "bid": str(bid),
            "ask": str(ask),
            "mid": str((D(str(bid)) + D(str(ask))) / 2),
            "timestamp": timestamp,
            "marketState": "open",
            "stale": False,
        }])


class EndToEndTradingFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "data" / "trading.sqlite3"
        self.connections = []

    def tearDown(self):
        self.temp.cleanup()

    def environment(self):
        return {
            "TRADING_ADMIN_KEY": ADMIN_KEY,
            "ACCOUNT_KEY_PEPPER": PEPPER,
            "BIQUOTE_SYMBOLS": ",".join(SYMBOLS),
            "TRADING_DATABASE_PATH": str(self.database),
            "TRADING_DEFAULT_BALANCE": "1000",
            "QUOTE_STALE_AFTER_SECONDS": "300",
        }

    def build_app(self):
        connection = FakeSignalRConnection()
        self.connections.append(connection)

        def runtime_factory(registry, symbols, **kwargs):
            kwargs["connection_factory"] = lambda _url: connection
            kwargs["backfill"] = lambda _symbol, _since: ()
            return TradingRuntime(registry, symbols, **kwargs)

        app = create_service(
            self.environment(),
            provider=FakeProvider(),
            runtime_factory=runtime_factory,
        )
        return app, connection

    def create_account(self, client):
        response = client.post(
            "/accounts",
            headers={"X-Admin-Key": ADMIN_KEY},
            json={"balance": "1000", "leverage": 100},
        )
        self.assertEqual(response.status_code, 201, response.text)
        payload = response.json()
        return payload["accountId"], payload["accountKey"]

    def auth(self, key):
        return {"X-Demo-Key": key}

    def test_pending_fill_tp_market_pnl_close_and_restart_recovery(self):
        app, connection = self.build_app()
        with TestClient(app) as client:
            self.assertEqual(app.state.trading_runtime.client.symbols, SYMBOLS)
            self.assertEqual(connection.sent, [("Subscribe", [list(SYMBOLS)])])
            account_id, key = self.create_account(client)
            auth = self.auth(key)
            instruments = client.get("/api/demo/instruments", headers=auth)
            self.assertEqual(instruments.status_code, 200, instruments.text)
            self.assertEqual({item["symbol"] for item in instruments.json()}, set(SYMBOLS))

            for index, symbol in enumerate(SYMBOLS, start=1):
                bid, ask = ("2000", "2001") if symbol == "XAUUSD" else ("100", "101")
                sequence = 1 if symbol == "XAUUSD" else index + 1
                connection.emit_tick(symbol, bid, ask, sequence)
            ready = client.get("/ready", headers={"X-Admin-Key": ADMIN_KEY})
            self.assertEqual(ready.status_code, 200, ready.text)
            self.assertEqual(ready.json()["missing_or_stale_symbols"], [])
            pending = client.post("/api/demo/orders", headers=auth, json={
                "symbol": "XAUUSD",
                "side": "buy",
                "type": "limit",
                "volume": "0.10",
                "price": "1999",
                "takeProfit": "2020",
            })
            self.assertEqual(pending.status_code, 201, pending.text)
            self.assertIsNotNone(pending.json()["order"])

            connection.emit_tick("XAUUSD", "1997", "1998", 8)
            positions = client.get("/api/demo/positions", headers=auth)
            self.assertEqual(positions.status_code, 200, positions.text)
            self.assertEqual(len(positions.json()), 1)
            self.assertEqual(positions.json()[0]["openPrice"], "1998")

            connection.emit_tick("XAUUSD", "2020", "2021", 9)
            self.assertEqual(client.get("/api/demo/positions", headers=auth).json(), [])
            history = client.get("/api/demo/history", headers=auth).json()
            self.assertEqual(history[0]["reason"], "take_profit")
            self.assertEqual(history[0]["profit"], "220.00")

            market = client.post("/api/demo/orders", headers=auth, json={
                "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.10",
            })
            self.assertEqual(market.status_code, 201, market.text)
            position_id = market.json()["position"]["id"]
            self.assertEqual(market.json()["position"]["openPrice"], "2021")

            connection.emit_tick("XAUUSD", "2030", "2031", 10)
            account = client.get("/api/demo/account", headers=auth).json()
            self.assertEqual(account["floatingProfit"], "90.00")
            self.assertEqual(account["equity"], "1302.00")

            closed = client.post(
                f"/api/demo/positions/{position_id}/close",
                headers=auth,
                json={},
            )
            self.assertEqual(closed.status_code, 200, closed.text)
            self.assertEqual(closed.json()["deals"][0]["reason"], "user")

            # Leave one position open to prove the account and trade state survive restart.
            reopened = client.post("/api/demo/orders", headers=auth, json={
                "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.10",
            })
            self.assertEqual(reopened.status_code, 201, reopened.text)
            persisted_position_id = reopened.json()["position"]["id"]
            self.assertEqual(reopened.json()["position"]["openPrice"], "2031")

        app2, connection2 = self.build_app()
        with TestClient(app2) as client:
            auth = self.auth(key)
            restored = client.get("/api/demo/positions", headers=auth)
            self.assertEqual(restored.status_code, 200, restored.text)
            self.assertEqual(len(restored.json()), 1)
            self.assertEqual(restored.json()[0]["id"], persisted_position_id)
            self.assertEqual(restored.json()[0]["openPrice"], "2031")

            connection2.emit_tick("XAUUSD", "2035", "2036", 11)
            refreshed = client.get("/api/demo/positions", headers=auth).json()
            self.assertEqual(refreshed[0]["currentPrice"], "2035")
            self.assertEqual(refreshed[0]["profit"], "40.00")
            self.assertEqual(client.get("/api/demo/account", headers=auth).json()["openPositions"], 1)

    def test_margin_call_stop_out_and_negative_balance_protection_path(self):
        app, connection = self.build_app()
        with TestClient(app) as client:
            _account_id, key = self.create_account(client)
            auth = self.auth(key)
            connection.emit_tick("XAUUSD", "2030", "2031", 1)

            opened = client.post("/api/demo/orders", headers=auth, json={
                "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.48",
            })
            self.assertEqual(opened.status_code, 201, opened.text)
            self.assertEqual(len(client.get("/api/demo/positions", headers=auth).json()), 1)

            connection.emit_tick("XAUUSD", "1900", "1901", 2)
            self.assertEqual(client.get("/api/demo/positions", headers=auth).json(), [])
            history = client.get("/api/demo/history", headers=auth).json()
            self.assertEqual(history[0]["reason"], "stop_out")
            account = client.get("/api/demo/account", headers=auth).json()
            self.assertEqual(account["openPositions"], 0)
            self.assertEqual(D(account["balance"]), D("0"))
            events = [event.event_type for event in app.state.trading_registry.get_engine(key).events]
            self.assertIn("margin_call", events)
            self.assertIn("stop_out", events)
            self.assertIn("negative_balance_reset", events)


if __name__ == "__main__":
    unittest.main()
