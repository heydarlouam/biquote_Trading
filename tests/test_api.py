from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import unittest
from pathlib import Path
import tempfile
from types import SimpleNamespace

try:
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
except ImportError:
    TestClient = None

from biquote_trading.accounts import TradingAccount
from biquote_trading.persistence import SQLiteStateStore
from biquote_trading.registry import AccountRegistry
from biquote_trading.api import create_app
from biquote_trading.catalogue import InstrumentCatalogue, InstrumentMetadata
from biquote_trading.domain import Instrument, Quote, Side
from biquote_trading.orders import OrderRequest, OrderType
from biquote_trading.engine import TradingEngine
from biquote_trading.market_data import QuoteStore


@unittest.skipIf(TestClient is None, "Install the optional API dependencies")
class ApiTests(unittest.TestCase):
    def setUp(self):
        instrument = Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2)
        catalogue = InstrumentCatalogue([InstrumentMetadata(instrument, "broker", True, 300)])
        self.catalogue = catalogue
        self.quotes = QuoteStore(stale_after_seconds=5)
        self.quotes.update(Quote("XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc)))
        self.engine = TradingEngine(TradingAccount(D("1000")))
        app = create_app(self.engine, self.quotes, self.catalogue, api_key="local-test-secret-key-at-least-24")
        self.app = app
        self.client = TestClient(app)
        self.headers = {"X-API-Key": "local-test-secret-key-at-least-24"}

    def test_cors_development_mode_allows_any_origin_and_preflight(self):
        app = create_app(
            self.engine, self.quotes, self.catalogue,
            api_key="local-test-secret-key-at-least-24",
            cors_allow_all=True,
        )
        client = TestClient(app)
        for origin in ("http://localhost:65204", "https://preview.example.net", "https://random.example.org"):
            with self.subTest(origin=origin):
                response = client.options(
                    "/orders",
                    headers={
                        "Origin": origin,
                        "Access-Control-Request-Method": "GET",
                        "Access-Control-Request-Headers": "authorization,content-type",
                    },
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers.get("access-control-allow-origin"), origin)

    def test_cors_restricted_mode_only_allows_configured_origins(self):
        app = create_app(
            self.engine, self.quotes, self.catalogue,
            api_key="local-test-secret-key-at-least-24",
            cors_origins=("https://trade.tmtrustmoney.com",),
            cors_allow_localhost=False,
            cors_allow_all=False,
        )
        client = TestClient(app)
        allowed = client.options(
            "/orders",
            headers={
                "Origin": "https://trade.tmtrustmoney.com",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertEqual(allowed.headers.get("access-control-allow-origin"), "https://trade.tmtrustmoney.com")
        for origin in ("http://localhost:65204", "https://unlisted.example.net"):
            with self.subTest(origin=origin):
                denied = client.options(
                    "/orders",
                    headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
                )
                self.assertEqual(denied.status_code, 400, denied.text)

    def test_authentication_and_health(self):
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.get("/account").status_code, 401)
        self.assertEqual(self.client.get("/account", headers=self.headers).status_code, 200)

    def test_unknown_routes_return_404_without_account_authentication(self):
        for path in ("/this-route-does-not-exist", "/accounts/not-an-account/extra", "/admin/not-a-real-endpoint"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 404, response.text)

    def test_known_route_with_unsupported_method_returns_405_without_authentication(self):
        response = self.client.put("/account")
        self.assertEqual(response.status_code, 405, response.text)

    def test_request_body_limit_rejects_oversized_body(self):
        response = self.client.post("/orders", content=b"x" * (1_048_576 + 1))
        self.assertEqual(response.status_code, 413, response.text)
        self.assertEqual(response.json()["detail"], "request_body_too_large")

    def test_quotes_endpoint_requires_auth_and_returns_quote_snapshot(self):
        denied = self.client.get("/quotes")
        self.assertEqual(denied.status_code, 401)

        # Use an isolated store: the normal fixture already contains a newer
        # quote, and QuoteStore correctly rejects an older out-of-order update.
        self.quotes = QuoteStore()
        source_timestamp = datetime.now(timezone.utc) - timedelta(seconds=600)
        self.quotes.update(Quote(
            "XAUUSD", D("2000"), D("2001"), source_timestamp, market_state="closed"
        ))
        app = create_app(
            self.engine, self.quotes, self.catalogue,
            api_key="local-test-secret-key-at-least-24",
        )
        self.client = TestClient(app)
        response = self.client.get("/quotes", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)

        payload = response.json()
        self.assertEqual(payload["count"], 1)
        self.assertEqual(len(payload["quotes"]), 1)
        quote = payload["quotes"][0]
        self.assertEqual(quote["symbol"], "XAUUSD")
        self.assertEqual(quote["bid"], "2000")
        self.assertEqual(quote["ask"], "2001")
        self.assertEqual(quote["timestamp"], source_timestamp.isoformat())
        self.assertEqual(quote["marketState"], "closed")
        self.assertTrue(quote["stale"])

    def test_account_summary_uses_last_known_price_for_stale_position_valuation(self):
        placed = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(placed.status_code, 201, placed.text)

        # This test explicitly controls the store's live-quote TTL so it does
        # not depend on the suite's wall-clock execution speed.
        self.quotes.update(Quote(
            "XAUUSD", D("2010"), D("2011"), datetime.now(timezone.utc),
            market_state="open", stale=True,
        ))
        self.assertTrue(self.quotes.get("XAUUSD").stale)

        response = self.client.get("/account", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["status"], "ACTIVE")
        self.assertEqual(payload["balance"], "996.00")
        self.assertEqual(payload["equity"], "1086.00")
        self.assertEqual(D(payload["freeMargin"]), D("885.9"))
        self.assertEqual(D(payload["floatingProfit"]), D("90"))
        self.assertEqual(payload["valuationStatus"], "last_known_prices")
        self.assertEqual(payload["unpricedSymbols"], [])
        self.assertEqual(payload["lastKnownSymbols"], ["XAUUSD"])

        positions = self.client.get("/positions", headers=self.headers)
        self.assertEqual(positions.status_code, 200, positions.text)
        self.assertEqual(positions.json()[0]["currentPrice"], "2010")
        self.assertEqual(D(positions.json()[0]["profit"]), D("90"))
        self.assertEqual(positions.json()[0]["quoteStatus"], "last_known")

    def test_market_order_and_close(self):
        response = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(response.status_code, 201, response.text)
        position_id = response.json()["position"]["id"]
        closed = self.client.post(f"/positions/{position_id}/close", headers={
            **self.headers, "Idempotency-Key": "api-close-001"
        }, json={})
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(closed.json()["deals"][0]["reason"], "user")
        self.assertEqual(self.client.get("/positions", headers=self.headers).json(), [])

    def test_unknown_instrument_is_not_accepted(self):
        response = self.client.post("/orders", headers=self.headers, json={
            "symbol": "UNKNOWN", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(response.status_code, 400)



    def test_authenticated_websocket_replays_events(self):
        placed = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(placed.status_code, 201, placed.text)
        with self.client.websocket_connect("/ws/events?after=0", headers=self.headers) as websocket:
            event = websocket.receive_json()
            self.assertEqual(event["event_type"], "position_opened")
            self.assertEqual(event["sequence"], 1)
            account_event = websocket.receive_json()
            self.assertEqual(account_event["type"], "ReceiveAccount")
            self.assertEqual(account_event["account"]["balance"], "996.00")

    def test_close_all_endpoint(self):
        placed = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(placed.status_code, 201, placed.text)
        response = self.client.post("/positions/close-all", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["deals"]), 1)
        self.assertEqual(self.client.get("/positions", headers=self.headers).json(), [])

    def test_order_idempotency_key_conflict_returns_409(self):
        headers = {**self.headers, "Idempotency-Key": "order-conflict-key"}
        payload = {"symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"}
        first = self.client.post("/orders", headers=headers, json=payload)
        self.assertEqual(first.status_code, 201, first.text)
        conflicting = self.client.post(
            "/orders", headers=headers, json={**payload, "volume": "0.2"}
        )
        self.assertEqual(conflicting.status_code, 409, conflicting.text)
        self.assertEqual(conflicting.json()["detail"], "idempotency_key_conflict")

    def test_close_idempotency_key_conflict_returns_409(self):
        placed = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(placed.status_code, 201, placed.text)
        position_id = placed.json()["position"]["id"]
        headers = {**self.headers, "Idempotency-Key": "close-conflict-key"}
        first = self.client.post(f"/positions/{position_id}/close", headers=headers, json={})
        self.assertEqual(first.status_code, 200, first.text)
        conflicting = self.client.post(
            f"/positions/{position_id}/close", headers=headers, json={"volume": "0.05"}
        )
        self.assertEqual(conflicting.status_code, 409, conflicting.text)
        self.assertEqual(conflicting.json()["detail"], "idempotency_key_conflict")

    def test_close_idempotency_retry_returns_original_deal(self):
        placed = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(placed.status_code, 201, placed.text)
        position_id = placed.json()["position"]["id"]
        headers = {**self.headers, "Idempotency-Key": "close-retry-key"}
        first = self.client.post(f"/positions/{position_id}/close", headers=headers, json={})
        self.assertEqual(first.status_code, 200, first.text)
        second = self.client.post(f"/positions/{position_id}/close", headers=headers, json={})
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["deals"][0]["id"], first.json()["deals"][0]["id"])



    def test_account_settings_patch_is_partial_and_name_can_be_cleared(self):
        changed = self.client.patch("/account", headers=self.headers, json={"leverage": 300})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(self.engine.account.settings.leverage, 300)
        cleared = self.client.patch("/account", headers=self.headers, json={"name": None})
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertIsNone(self.engine.account.settings.name)



    def test_history_cursor_uses_unique_deal_ids(self):
        deal_ids = []
        for _ in range(2):
            placed = self.client.post("/orders", headers=self.headers, json={
                "symbol": "XAUUSD", "side": "buy", "volume": "0.1"
            })
            position_id = placed.json()["position"]["id"]
            closed = self.client.post(f"/positions/{position_id}/close", headers=self.headers, json={})
            deal_ids.append(closed.json()["deals"][0]["id"])
        page = self.client.get("/history?limit=10", headers=self.headers)
        self.assertEqual([x["id"] for x in page.json()], list(reversed(deal_ids)))
        older = self.client.get(f"/history?limit=10&before={deal_ids[1]}", headers=self.headers)
        self.assertEqual([x["id"] for x in older.json()], [deal_ids[0]])

    def test_reset_restores_initial_balance(self):
        placed = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        position_id = placed.json()["position"]["id"]
        self.client.post(f"/positions/{position_id}/close", headers=self.headers, json={})
        self.assertNotEqual(self.engine.account.balance, D("1000"))
        reset = self.client.post("/account/reset", headers=self.headers, json={})
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertEqual(reset.json()["balance"], "1000")




    def test_biquote_demo_route_aliases_and_demo_key_header(self):
        headers = {"X-Demo-Key": "local-test-secret-key-at-least-24"}
        account = self.client.get("/api/demo/account", headers=headers)
        self.assertEqual(account.status_code, 200, account.text)
        instrument = self.client.get("/api/demo/instruments/XAUUSD")
        self.assertEqual(instrument.status_code, 200)
        self.assertEqual(instrument.json()["contractSize"], "100")
        quotes = self.client.get("/api/demo/quotes", headers=headers)
        self.assertEqual(quotes.status_code, 200, quotes.text)
        self.assertEqual(quotes.json()["count"], 1)
        placed = self.client.post("/api/demo/orders", headers=headers, json={
            "symbol": "XAUUSD", "side": "buy", "volume": 0.1
        })
        self.assertEqual(placed.status_code, 201, placed.text)
        self.assertIsNotNone(placed.json()["position"])

    def test_public_instrument_contract_and_camel_case_order_fields(self):
        instrument = self.client.get("/instruments/XAUUSD")
        self.assertEqual(instrument.status_code, 200)
        self.assertEqual(instrument.json()["contractSize"], "100")
        placed = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "volume": "0.1", "stopLoss": "1990"
        })
        self.assertEqual(placed.status_code, 201, placed.text)
        self.assertEqual(placed.json()["position"]["stopLoss"], "1990")

    def test_invalid_stops_return_400(self):
        response = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1",
            "stop_loss": "2005"
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn("invalid_stops", response.json()["detail"])

    def test_market_closed_returns_specific_409(self):
        self.quotes.update(Quote("XAUUSD", D("2000"), D("2001"),
                                 datetime.now(timezone.utc), market_state="closed"))
        response = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "market_closed: the market session is closed")

    def test_stale_open_market_quote_returns_503_not_market_closed(self):
        self.quotes.update(Quote(
            "XAUUSD", D("2000"), D("2001"),
            datetime.now(timezone.utc),
            market_state="open",
            stale=True,
        ))
        response = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(response.status_code, 503)
        self.assertTrue(response.json()["detail"].startswith("stale_quote:"))

    def test_unknown_market_state_returns_specific_503(self):
        self.quotes.update(Quote(
            "XAUUSD", D("2000"), D("2001"),
            datetime.now(timezone.utc), market_state="unknown",
        ))
        response = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(response.status_code, 503)
        self.assertTrue(response.json()["detail"].startswith("market_state_unknown:"))

    def test_missing_quote_returns_specific_503(self):
        with self.quotes._lock:
            self.quotes._quotes.clear()
        response = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(response.status_code, 503)
        self.assertTrue(response.json()["detail"].startswith("quote_missing:"))

    def test_disconnected_feed_returns_specific_503_before_quote_validation(self):
        feed = SimpleNamespace(
            connected=False,
            subscription_confirmed=False,
            subscription_status=lambda: {
                "connected": False, "confirmed_symbols": [], "missing_symbols": ["XAUUSD"]
            },
        )
        self.app.state.trading_runtime = SimpleNamespace(client=feed)
        response = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(response.status_code, 503)
        self.assertTrue(response.json()["detail"].startswith("feed_disconnected:"))

    def test_invalid_upstream_quote_returns_specific_502(self):
        feed = SimpleNamespace(
            connected=True,
            subscription_confirmed=True,
            quote_status=lambda _symbol: {
                "invalid": True, "last_error": "ValueError: bid must be below ask"
            },
            subscription_status=lambda: {
                "connected": True, "confirmed_symbols": ["XAUUSD"], "missing_symbols": []
            },
        )
        self.app.state.trading_runtime = SimpleNamespace(client=feed)
        response = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(response.status_code, 502)
        self.assertTrue(response.json()["detail"].startswith("invalid_quote:"))

    def test_unconfirmed_symbol_subscription_returns_specific_503(self):
        feed = SimpleNamespace(
            connected=True,
            subscription_confirmed=False,
            subscription_status=lambda: {
                "connected": True, "confirmed_symbols": [], "missing_symbols": ["XAUUSD"]
            },
        )
        self.app.state.trading_runtime = SimpleNamespace(client=feed)
        response = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(response.status_code, 503)
        self.assertTrue(response.json()["detail"].startswith("feed_subscription_unconfirmed:"))

    def test_invalid_decimal_string_returns_400(self):
        response = self.client.post("/orders", headers=self.headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "not-a-number"
        })
        self.assertEqual(response.status_code, 400)


@unittest.skipIf(TestClient is None, "Install the optional API dependencies")
class MultiAccountApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = SQLiteStateStore(Path(self.temp.name) / "multi.sqlite3")
        self.registry = AccountRegistry(self.store, pepper="multi-account-test-pepper-32-characters-minimum")
        instrument = Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2)
        self.catalogue = InstrumentCatalogue([InstrumentMetadata(instrument, "broker", True, 300)])
        self.quotes = QuoteStore()
        self.quotes.update(Quote("XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc)))
        self.client = TestClient(create_app(None, self.quotes, self.catalogue,
                                            registry=self.registry,
                                            admin_key="admin-secret-key-at-least-24-characters"))

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def create_account(self, name):
        response = self.client.post("/accounts", headers={
            "X-Admin-Key": "admin-secret-key-at-least-24-characters"
        }, json={"balance": "1200", "name": name})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_registry_account_reset_route_reaches_engine_reset(self):
        account = self.create_account("Reset me")
        headers = {"X-API-Key": account["accountKey"]}
        placed = self.client.post("/orders", headers=headers, json={
            "symbol": "XAUUSD", "side": "buy", "volume": "0.1"
        })
        self.assertEqual(placed.status_code, 201, placed.text)
        reset = self.client.post("/account/reset", headers=headers, json={})
        self.assertEqual(reset.status_code, 403, reset.text)
        self.assertEqual(len(self.client.get("/positions", headers=headers).json()), 1)

    def test_admin_credit_cannot_exceed_registry_max_balance(self):
        created = self.client.post("/accounts", headers={
            "X-Admin-Key": "admin-secret-key-at-least-24-characters"
        }, json={"balance": "9999999", "name": "At cap"})
        self.assertEqual(created.status_code, 201, created.text)
        response = self.client.post(f"/accounts/{created.json()['accountId']}/balance", headers={
            "X-Admin-Key": "admin-secret-key-at-least-24-characters"
        }, json={"amount": "2", "operation": "credit"})
        self.assertEqual(response.status_code, 400, response.text)


    def test_admin_can_rotate_key_and_revoke_account(self):
        account = self.create_account("Rotate me")
        old_headers = {"X-API-Key": account["accountKey"]}
        admin = {"X-Admin-Key": "admin-secret-key-at-least-24-characters"}
        rotated = self.client.post(f"/accounts/{account['accountId']}/rotate-key", headers=admin)
        self.assertEqual(rotated.status_code, 200, rotated.text)
        new_key = rotated.json()["accountKey"]
        self.assertEqual(self.client.get("/account", headers=old_headers).status_code, 401)
        self.assertEqual(self.client.get("/account", headers={"X-API-Key": new_key}).status_code, 200)
        deleted = self.client.delete(f"/accounts/{account['accountId']}", headers=admin)
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(self.client.get("/account", headers={"X-API-Key": new_key}).status_code, 401)

    def test_new_account_api_defaults_include_zero_equity_risk_levels(self):
        admin = {"X-Admin-Key": "admin-secret-key-at-least-24-characters"}
        response = self.client.post("/accounts", headers=admin, json={})
        self.assertEqual(response.status_code, 201, response.text)
        account = response.json()["account"]
        self.assertEqual(account["balance"], "0")
        self.assertEqual(account["leverage"], 300)
        self.assertEqual(account["stopOutLevel"], "0")
        self.assertEqual(account["marginCallLevel"], "0")

    def test_admin_audit_records_successful_actions_and_denied_authentication(self):
        admin = {"X-Admin-Key": "admin-secret-key-at-least-24-characters"}
        created = self.client.post("/accounts", headers=admin, json={"balance": "250"})
        self.assertEqual(created.status_code, 201, created.text)

        denied = self.client.get("/accounts", headers={"X-Admin-Key": "incorrect-admin-key"})
        self.assertEqual(denied.status_code, 401)

        audit = self.client.get("/admin/audit", headers=admin)
        self.assertEqual(audit.status_code, 200, audit.text)
        events = audit.json()["events"]
        self.assertTrue(any(
            event["action"] == "account_created"
            and event["account_id"] == created.json()["accountId"]
            for event in events
        ))
        self.assertTrue(any(
            event["action"] == "admin_authentication" and event["outcome"] == "denied"
            for event in events
        ))
        self.assertNotIn("accountKey", str(events))

    def test_unknown_routes_are_rate_limited_without_authentication(self):
        limited = TestClient(create_app(
            None, self.quotes, self.catalogue,
            registry=self.registry,
            admin_key="admin-secret-key-at-least-24-characters",
            rate_limit_requests=1,
            rate_limit_window_seconds=60,
        ))
        first = limited.get("/not-a-real-route")
        second = limited.get("/another-unknown-route")
        self.assertEqual(first.status_code, 404, first.text)
        self.assertEqual(second.status_code, 429, second.text)
        self.assertIn("Retry-After", second.headers)

    def test_admin_rate_limit_returns_429_and_retry_after(self):
        limited = TestClient(create_app(
            None, self.quotes, self.catalogue, registry=self.registry,
            admin_key="admin-secret-key-at-least-24-characters",
            admin_rate_limit_requests=1, rate_limit_window_seconds=60,
        ))
        admin = {"X-Admin-Key": "admin-secret-key-at-least-24-characters"}
        first = limited.post("/accounts", headers=admin, json={})
        self.assertEqual(first.status_code, 201, first.text)
        second = limited.get("/accounts", headers=admin)
        self.assertEqual(second.status_code, 429, second.text)
        self.assertIn("Retry-After", second.headers)

    def test_account_creation_is_admin_only(self):
        denied = self.client.post("/accounts", json={})
        self.assertEqual(denied.status_code, 401)
        admin = {"X-Admin-Key": "admin-secret-key-at-least-24-characters"}
        too_large = self.client.post("/accounts", headers=admin, json={"balance": "10000001"})
        self.assertEqual(too_large.status_code, 400, too_large.text)
        created = self.create_account("Account A")
        self.assertTrue(created["accountKey"])
        self.assertEqual(created["account"]["balance"], "1200")


    def test_admin_can_update_settings_for_selected_account_only(self):
        selected = self.create_account("Selected settings")
        other = self.create_account("Other settings")
        admin = {"X-Admin-Key": "admin-secret-key-at-least-24-characters"}
        selected_user = {"X-API-Key": selected["accountKey"]}
        other_user = {"X-API-Key": other["accountKey"]}

        denied = self.client.patch(
            f"/accounts/{selected['accountId']}/settings",
            headers=selected_user,
            json={"leverage": 150},
        )
        self.assertEqual(denied.status_code, 401)

        updated = self.client.patch(
            f"/accounts/{selected['accountId']}/settings",
            headers=admin,
            json={"leverage": 150, "stopOutLevel": "25", "marginCallLevel": "40", "name": "Selected updated"},
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["leverage"], 150)
        self.assertEqual(updated.json()["stopOutLevel"], "25")
        self.assertEqual(updated.json()["marginCallLevel"], "40")
        self.assertEqual(updated.json()["name"], "Selected updated")
        self.assertEqual(self.client.get("/account", headers=selected_user).json()["leverage"], 150)
        self.assertEqual(self.client.get("/account", headers=other_user).json()["leverage"], 300)
        self.assertEqual(self.client.get("/account", headers=other_user).json()["name"], "Other settings")

    def test_admin_can_credit_and_debit_balance_by_account_id(self):
        account = self.create_account("Balance adjustment")
        admin = {"X-Admin-Key": "admin-secret-key-at-least-24-characters"}
        user = {"X-API-Key": account["accountKey"]}

        credited = self.client.post(
            f"/accounts/{account['accountId']}/balance",
            headers=admin,
            json={"amount": "250", "operation": "credit"},
        )
        self.assertEqual(credited.status_code, 200, credited.text)
        self.assertEqual(credited.json()["balance"], "1450")

        debited = self.client.post(
            f"/accounts/{account['accountId']}/balance",
            headers=admin,
            json={"amount": "50", "operation": "debit"},
        )
        self.assertEqual(debited.status_code, 200, debited.text)
        self.assertEqual(debited.json()["balance"], "1400")
        self.assertEqual(self.client.get("/account", headers=user).json()["balance"], "1400")

        denied = self.client.post(
            f"/accounts/{account['accountId']}/balance",
            json={"amount": "1", "operation": "credit"},
        )
        self.assertEqual(denied.status_code, 401)

    def test_websocket_refreshes_account_snapshot_committed_by_other_registry(self):
        account = self.create_account("Cross process account")
        other_store = SQLiteStateStore(Path(self.temp.name) / "multi.sqlite3")
        other_registry = AccountRegistry(other_store, pepper="multi-account-test-pepper-32-characters-minimum")
        other_engine = other_registry.get_engine_by_id(account["accountId"])
        instrument = self.catalogue.get("XAUUSD").instrument
        quote = self.quotes.snapshot()["XAUUSD"]
        other_engine.place_order(
            OrderRequest(instrument, Side.BUY, OrderType.MARKET, D("0.1")),
            {"XAUUSD": quote},
        )

        with self.client.websocket_connect("/ws/events?after=0", headers={"X-API-Key": account["accountKey"]}) as websocket:
            event = websocket.receive_json()
            self.assertEqual(event["event_type"], "position_opened")
            account_update = websocket.receive_json()
            self.assertEqual(account_update["type"], "ReceiveAccount")
            self.assertEqual(account_update["account"]["openPositions"], 1)
        other_store.close()

    def test_websocket_account_failure_closes_only_the_connection(self):
        account = self.create_account("Isolated websocket failure")
        original = self.registry.get_engine_by_id
        calls = 0

        def fail_after_authentication(account_id):
            nonlocal calls
            calls += 1
            if calls == 1:
                return original(account_id)
            raise RuntimeError("simulated durable account read failure")

        self.registry.get_engine_by_id = fail_after_authentication
        try:
            with self.client.websocket_connect(
                "/ws/events?after=0",
                headers={"X-API-Key": account["accountKey"]},
            ) as websocket:
                closed = websocket.receive()
            self.assertEqual(closed["type"], "websocket.close")
            self.assertEqual(closed["code"], 1011)
        finally:
            self.registry.get_engine_by_id = original

        # The HTTP application remains usable after the failed WebSocket session.
        self.assertEqual(
            self.client.get("/health").status_code,
            401,
        )

    def test_account_websocket_uses_account_key(self):
        account = self.create_account("Realtime account")
        headers = {"X-API-Key": account["accountKey"]}
        placed = self.client.post("/orders", headers=headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(placed.status_code, 201, placed.text)
        with self.client.websocket_connect("/ws/events?after=0", headers=headers) as websocket:
            event = websocket.receive_json()
            self.assertEqual(event["event_type"], "position_opened")
            self.assertEqual(event["aggregate_id"], placed.json()["position"]["id"])

    def test_one_time_websocket_ticket_works_without_browser_custom_headers(self):
        account = self.create_account("Ticket realtime account")
        headers = {"X-Demo-Key": account["accountKey"]}
        issued = self.client.post("/api/demo/ws/ticket", headers=headers)
        self.assertEqual(issued.status_code, 200, issued.text)
        ticket = issued.json()["ticket"]
        self.assertEqual(issued.json()["expiresInSeconds"], 30)
        self.assertEqual(issued.headers.get("cache-control"), "no-store")
        with self.client.websocket_connect(f"/api/demo/ws/events?ticket={ticket}&after=0") as websocket:
            message = websocket.receive_json()
            self.assertEqual(message["type"], "ReceiveAccount")
        with self.assertRaises(WebSocketDisconnect) as raised:
            with self.client.websocket_connect(f"/ws/events?ticket={ticket}"):
                pass
        self.assertEqual(raised.exception.code, 4401)

    def test_instruments_require_an_authenticated_customer(self):
        account = self.create_account("Instrument access")
        headers = {"X-API-Key": account["accountKey"]}
        self.assertEqual(self.client.get("/instruments").status_code, 401)
        listing = self.client.get("/instruments", headers=headers)
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(listing.json()[0]["symbol"], "XAUUSD")
        detail = self.client.get("/api/demo/instruments/XAUUSD", headers=headers)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["contractSize"], "100")
        self.assertEqual(self.client.get("/account").status_code, 401)

    def test_admin_delete_route_is_only_admin_authorized(self):
        account = self.create_account("Admin delete auth")
        denied = self.client.delete(f"/accounts/{account['accountId']}")
        self.assertEqual(denied.status_code, 401)
        admin = {"X-Admin-Key": "admin-secret-key-at-least-24-characters"}
        deleted = self.client.delete(f"/accounts/{account['accountId']}", headers=admin)
        self.assertEqual(deleted.status_code, 204)

    def test_registry_demo_alias_uses_x_demo_key(self):
        account = self.create_account("Demo header account")
        headers = {"X-Demo-Key": account["accountKey"]}
        summary = self.client.get("/api/demo/account", headers=headers)
        self.assertEqual(summary.status_code, 200, summary.text)
        placed = self.client.post("/api/demo/orders", headers=headers, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(placed.status_code, 201, placed.text)
        self.assertEqual(self.client.get("/api/demo/health").status_code, 401)

    def test_account_keys_isolate_trading_state(self):
        a = self.create_account("Account A")
        b = self.create_account("Account B")
        headers_a = {"X-API-Key": a["accountKey"]}
        headers_b = {"X-API-Key": b["accountKey"]}
        self.assertEqual(self.client.get("/account", headers=headers_a).json()["balance"], "1200")
        placed = self.client.post("/orders", headers=headers_a, json={
            "symbol": "XAUUSD", "side": "buy", "type": "market", "volume": "0.1"
        })
        self.assertEqual(placed.status_code, 201, placed.text)
        self.assertEqual(len(self.client.get("/positions", headers=headers_a).json()), 1)
        self.assertEqual(self.client.get("/positions", headers=headers_b).json(), [])
        deleted = self.client.delete("/account", headers=headers_a)
        self.assertEqual(deleted.status_code, 403, deleted.text)
        admin = {"X-Admin-Key": "admin-secret-key-at-least-24-characters"}
        revoked = self.client.delete(f"/accounts/{a['accountId']}", headers=admin)
        self.assertEqual(revoked.status_code, 204, revoked.text)
        self.assertEqual(self.client.get("/account", headers=headers_a).status_code, 401)
        self.assertEqual(self.client.get("/account", headers=headers_b).status_code, 200)



@unittest.skipIf(TestClient is None, "Install the optional API dependencies")
class EmailPasswordAuthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = SQLiteStateStore(Path(self.temp.name) / "auth.sqlite3")
        self.registry = AccountRegistry(
            self.store, pepper="email-auth-test-pepper-at-least-32-characters",
        )
        instrument = Instrument("XAUUSD", D("100"), "USD", D("0.01"), D("0.01"), D("1000"), 2)
        catalogue = InstrumentCatalogue([InstrumentMetadata(instrument, "broker", True, 300)])
        quotes = QuoteStore()
        quotes.update(Quote("XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc)))
        self.client = TestClient(create_app(
            None, quotes, catalogue, registry=self.registry,
            admin_key="admin-registration-test-key-at-least-24-chars",
        ))

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_user_register_login_refresh_and_role_isolation(self):
        registered = self.client.post("/auth/register", json={
            "fullName": "Test User", "email": "user@example.test", "password": "secure-password-123",
        })
        self.assertEqual(registered.status_code, 201, registered.text)
        session = registered.json()
        self.assertEqual(session["user"]["role"], "user")
        headers = {"Authorization": "Bearer " + session["accessToken"]}
        self.assertEqual(self.client.get("/account", headers=headers).status_code, 200)
        self.assertEqual(self.client.get("/accounts", headers=headers).status_code, 403)

        refreshed = self.client.post("/auth/refresh", json={"refreshToken": session["refreshToken"]})
        self.assertEqual(refreshed.status_code, 200, refreshed.text)
        self.assertNotEqual(refreshed.json()["refreshToken"], session["refreshToken"])
        self.assertEqual(self.client.post("/auth/refresh", json={
            "refreshToken": session["refreshToken"],
        }).status_code, 401)
        self.assertEqual(self.client.get("/account", headers=headers).status_code, 401)
        login = self.client.post("/auth/login", json={
            "email": "USER@example.test", "password": "secure-password-123",
        })
        self.assertEqual(login.status_code, 200, login.text)
        self.assertEqual(login.json()["user"]["accountId"], session["user"]["accountId"])

    def test_admin_registration_requires_master_key_and_login_does_not(self):
        denied = self.client.post("/auth/admin/register", json={
            "fullName": "Test Admin", "email": "admin@example.test",
            "password": "secure-password-123", "adminKey": "wrong-key",
        })
        self.assertEqual(denied.status_code, 401)
        created = self.client.post("/auth/admin/register", json={
            "fullName": "Test Admin", "email": "admin@example.test",
            "password": "secure-password-123",
            "adminKey": "admin-registration-test-key-at-least-24-chars",
        })
        self.assertEqual(created.status_code, 201, created.text)
        session = created.json()
        self.assertEqual(session["user"]["role"], "admin")
        admin_headers = {"Authorization": "Bearer " + session["accessToken"]}
        self.assertEqual(self.client.get("/accounts", headers=admin_headers).status_code, 200)
        self.assertEqual(self.client.get("/account", headers=admin_headers).status_code, 403)
        self.assertEqual(self.client.get("/accounts", headers={
            "X-Admin-Key": "admin-registration-test-key-at-least-24-chars",
        }).status_code, 401)

        login = self.client.post("/auth/login", json={
            "email": "admin@example.test", "password": "secure-password-123",
        })
        self.assertEqual(login.status_code, 200, login.text)
        self.assertEqual(login.json()["user"]["role"], "admin")

    def test_customer_api_is_restricted_and_health_is_admin_only(self):
        registered = self.client.post("/auth/register", json={
            "fullName": "Restricted User", "email": "restricted@example.test",
            "password": "secure-password-123",
        })
        self.assertEqual(registered.status_code, 201, registered.text)
        user_headers = {"Authorization": "Bearer " + registered.json()["accessToken"]}

        # Trading pages and their required read APIs remain available to customers.
        self.assertEqual(self.client.get("/account", headers=user_headers).status_code, 200)
        self.assertEqual(self.client.get("/quotes", headers=user_headers).status_code, 200)
        self.assertEqual(self.client.get("/instruments", headers=user_headers).status_code, 200)
        self.assertEqual(self.client.get("/instruments/XAUUSD", headers=user_headers).status_code, 200)
        self.assertEqual(self.client.get("/orders", headers=user_headers).status_code, 200)
        self.assertEqual(self.client.get("/positions", headers=user_headers).status_code, 200)
        self.assertEqual(self.client.get("/history", headers=user_headers).status_code, 200)

        # Account administration, diagnostics and non-page operations are not customer APIs.
        self.assertEqual(self.client.get("/health").status_code, 401)
        self.assertEqual(self.client.get("/health", headers=user_headers).status_code, 403)
        self.assertEqual(self.client.get("/accounts", headers=user_headers).status_code, 403)
        self.assertEqual(self.client.patch("/account", headers=user_headers, json={"leverage": 100}).status_code, 403)
        self.assertEqual(self.client.post("/account/reset", headers=user_headers, json={}).status_code, 403)
        self.assertEqual(self.client.delete("/account", headers=user_headers).status_code, 403)

        admin_created = self.client.post("/auth/admin/register", json={
            "fullName": "Restricted Admin", "email": "restricted-admin@example.test",
            "password": "secure-password-123",
            "adminKey": "admin-registration-test-key-at-least-24-chars",
        })
        self.assertEqual(admin_created.status_code, 201, admin_created.text)
        admin_headers = {"Authorization": "Bearer " + admin_created.json()["accessToken"]}
        self.assertEqual(self.client.get("/health", headers=admin_headers).status_code, 200)
        self.assertEqual(self.client.get("/accounts", headers=admin_headers).status_code, 200)
        self.assertEqual(self.client.get("/ready", headers=admin_headers).status_code, 404)

    def test_duplicate_email_and_weak_password_are_rejected(self):
        payload = {"fullName": "User One", "email": "same@example.test", "password": "secure-password-123"}
        self.assertEqual(self.client.post("/auth/register", json=payload).status_code, 201)
        duplicate = self.client.post("/auth/register", json=payload)
        self.assertEqual(duplicate.status_code, 409)
        weak = self.client.post("/auth/register", json={
            "fullName": "Weak User", "email": "weak@example.test", "password": "short",
        })
        self.assertEqual(weak.status_code, 400)


if __name__ == "__main__":
    unittest.main()
