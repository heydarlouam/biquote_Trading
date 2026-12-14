from datetime import datetime, timezone
from decimal import Decimal as D
import unittest

try:
    from fastapi.testclient import TestClient
except ImportError:
    TestClient = None

from biquote_trading.accounts import TradingAccount
from biquote_trading.api import create_app
from biquote_trading.catalogue import InstrumentCatalogue, InstrumentMetadata
from biquote_trading.domain import Instrument, Quote
from biquote_trading.engine import TradingEngine
from biquote_trading.market_data import QuoteStore


@unittest.skipIf(TestClient is None, "Install the optional API dependencies")
class ApiTests(unittest.TestCase):
    def setUp(self):
        instrument = Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2)
        catalogue = InstrumentCatalogue([InstrumentMetadata(instrument, "broker", True, 300)])
        self.quotes = QuoteStore()
        self.quotes.update(Quote("XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc)))
        self.engine = TradingEngine(TradingAccount(D("1000")))
        app = create_app(self.engine, self.quotes, catalogue, api_key="local-test-secret-key-at-least-24")
        self.client = TestClient(app)
        self.headers = {"X-API-Key": "local-test-secret-key-at-least-24"}

    def test_authentication_and_health(self):
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.get("/account").status_code, 401)
        self.assertEqual(self.client.get("/account", headers=self.headers).status_code, 200)

    def test_market_order_and_close(self):
        response = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(response.status_code, 200, response.text)
        position_id = response.json()["id"]
        closed = self.client.post(f"/positions/{position_id}/close", headers={
            **self.headers, "Idempotency-Key": "api-close-001"
        }, json={})
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(closed.json()["reason"], "user")
        self.assertEqual(self.client.get("/positions", headers=self.headers).json(), [])

    def test_unknown_instrument_is_not_accepted(self):
        response = self.client.post("/orders", headers=self.headers, json={
            "symbol": "UNKNOWN", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(response.status_code, 404)


    def test_close_all_endpoint(self):
        placed = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(placed.status_code, 200, placed.text)
        response = self.client.post("/positions/close-all", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()), 1)
        self.assertEqual(self.client.get("/positions", headers=self.headers).json(), [])


    def test_invalid_decimal_string_returns_422(self):
        response = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "not-a-number"
        })
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
