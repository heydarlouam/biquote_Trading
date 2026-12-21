from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path
import tempfile
import time
import unittest

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from biquote_trading.catalogue import FXRate, InstrumentMetadata
from biquote_trading.domain import Instrument, Quote
from biquote_trading.service import create_service
from scripts.sqlite_backup import verify_backup


class FakeProvider:
    def __init__(self, profit_currency="USD"):
        self.profit_currency = profit_currency

    def fetch_many(self, symbols, *, leverage):
        return tuple(
            InstrumentMetadata(
                Instrument(symbol, D("100"), self.profit_currency, D("0.01"),
                           D("0.01"), D("1000"), 2),
                "broker", True, leverage,
            )
            for symbol in symbols
        )


class RuntimeStub:
    def __init__(self, registry, symbols, **kwargs):
        self.registry = registry
        self.symbols = tuple(symbols)
        self.kwargs = kwargs
        self.started = False
        self.stopped = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    @property
    def is_started(self):
        return self.started


class SubscriptionClientStub:
    def __init__(self):
        self.connected = True
        self.subscription_confirmed = False

    def subscription_status(self):
        return {
            "connected": self.connected,
            "generation": 2,
            "pending": not self.subscription_confirmed,
            "confirmed_symbols": ["XAUUSD"] if self.subscription_confirmed else [],
            "missing_symbols": [] if self.subscription_confirmed else ["XAUUSD"],
            "last_error": None,
        }

    def backfill_status(self):
        return {
            "pending_symbols": ["XAUUSD"],
            "symbols": {
                "XAUUSD": {
                    "state": "pending",
                    "attempts": 3,
                    "last_error": "TimeoutError: history timed out",
                }
            },
        }


class SubscriptionRuntimeStub(RuntimeStub):
    def __init__(self, registry, symbols, **kwargs):
        super().__init__(registry, symbols, **kwargs)
        self.client = SubscriptionClientStub()


class ServiceFactoryTests(unittest.TestCase):
    def environment(self, directory, **extra):
        values = {
            "TRADING_ADMIN_KEY": "admin-secret-key-at-least-24-characters",
            "ACCOUNT_KEY_PEPPER": "service-test-pepper-with-at-least-32-characters",
            "BIQUOTE_SYMBOLS": "XAUUSD",
            "TRADING_DATABASE_PATH": str(Path(directory) / "data" / "service.sqlite3"),
        }
        values.update(extra)
        return values

    def test_localhost_cors_development_mode_allows_any_local_port_only(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_service(
                self.environment(
                    directory,
                    TRADING_CORS_ORIGINS="https://trade.tmtrustmoney.com",
                    TRADING_CORS_ALLOW_LOCALHOST="true",
                ),
                provider=FakeProvider(),
                runtime_factory=RuntimeStub,
            )
            with TestClient(app) as client:
                allowed = client.options(
                    "/account",
                    headers={
                        "Origin": "http://localhost:53523",
                        "Access-Control-Request-Method": "GET",
                        "Access-Control-Request-Headers": "X-Demo-Key",
                    },
                )
                self.assertEqual(allowed.status_code, 200, allowed.text)
                self.assertEqual(
                    allowed.headers.get("access-control-allow-origin"),
                    "http://localhost:53523",
                )

                loopback_ip = client.options(
                    "/account",
                    headers={
                        "Origin": "http://127.0.0.1:61001",
                        "Access-Control-Request-Method": "GET",
                    },
                )
                self.assertEqual(loopback_ip.status_code, 200, loopback_ip.text)

                remote = client.options(
                    "/account",
                    headers={
                        "Origin": "https://evil.example",
                        "Access-Control-Request-Method": "GET",
                    },
                )
                self.assertNotEqual(
                    remote.headers.get("access-control-allow-origin"),
                    "https://evil.example",
                )

                response = client.get(
                    "/account",
                    headers={"Origin": "http://localhost:53523"},
                )
                self.assertEqual(response.status_code, 401)
                self.assertEqual(
                    response.headers.get("access-control-allow-origin"),
                    "http://localhost:53523",
                )

    def test_localhost_cors_is_disabled_by_default(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_service(
                self.environment(directory),
                provider=FakeProvider(),
                runtime_factory=RuntimeStub,
            )
            with TestClient(app) as client:
                response = client.options(
                    "/account",
                    headers={
                        "Origin": "http://localhost:53523",
                        "Access-Control-Request-Method": "GET",
                    },
                )
                self.assertNotEqual(
                    response.headers.get("access-control-allow-origin"),
                    "http://localhost:53523",
                )

    def test_builds_authenticated_app_and_lifecycle_hooks(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_service(
                self.environment(
                    directory,
                    BIQUOTE_BASE_URL="https://feed.example.test",
                    BIQUOTE_HTTP_TIMEOUT_SECONDS="3.5",
                    QUOTE_STALE_AFTER_SECONDS="120",
                ),
                provider=FakeProvider(),
                runtime_factory=RuntimeStub,
            )
            runtime = app.state.trading_runtime
            self.assertEqual(runtime.symbols, ("XAUUSD",))
            self.assertEqual(runtime.kwargs["backfill"].base_url, "https://feed.example.test")
            self.assertEqual(runtime.kwargs["backfill"].timeout, 3.5)
            self.assertEqual(runtime.kwargs["backfill"].max_age_seconds, 300)
            with TestClient(app) as client:
                self.assertEqual(client.get("/health", headers={"X-Admin-Key": "admin-secret-key-at-least-24-characters"}).status_code, 200)
                self.assertTrue(runtime.started)
                self.assertEqual(client.get("/ready", headers={"X-Admin-Key": "admin-secret-key-at-least-24-characters"}).status_code, 503)
                app.state.trading_quotes.update(
                    Quote("XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc))
                )
                ready = client.get("/ready", headers={"X-Admin-Key": "admin-secret-key-at-least-24-characters"})
                self.assertEqual(ready.status_code, 200)
                self.assertEqual(ready.json()["status"], "ready")
            self.assertTrue(runtime.stopped)

    def test_service_creates_verified_scheduled_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_service(
                self.environment(
                    directory,
                    TRADING_BACKUP_INTERVAL_SECONDS="3600",
                ),
                provider=FakeProvider(),
                runtime_factory=RuntimeStub,
            )
            backup_dir = Path(directory) / "data" / "backups"
            with TestClient(app):
                deadline = time.monotonic() + 3
                backups = ()
                while time.monotonic() < deadline:
                    backups = tuple(backup_dir.glob("trading-*.sqlite3"))
                    if backups:
                        break
                    time.sleep(0.01)
                self.assertEqual(len(backups), 1)
                verify_backup(backups[0])

    def test_ready_accepts_stale_last_quote_when_market_is_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_service(
                self.environment(directory),
                provider=FakeProvider(),
                runtime_factory=RuntimeStub,
            )
            with TestClient(app) as client:
                app.state.trading_quotes.update(
                    Quote(
                        "XAUUSD", D("2000"), D("2001"),
                        datetime.now(timezone.utc), market_state="closed", stale=True,
                    )
                )
                ready = client.get("/ready", headers={"X-Admin-Key": "admin-secret-key-at-least-24-characters"})
                self.assertEqual(ready.status_code, 200, ready.text)
                self.assertEqual(ready.json()["missing_or_stale_symbols"], [])

    def test_serves_built_web_terminal_from_same_origin_when_configured(self):
        with tempfile.TemporaryDirectory() as directory:
            web_dist = Path(directory) / "web" / "dist"
            assets = web_dist / "assets"
            assets.mkdir(parents=True)
            (web_dist / "index.html").write_text(
                '<!doctype html><html><body><div id="root">terminal</div></body></html>',
                encoding="utf-8",
            )
            (assets / "app.js").write_text("window.__terminalLoaded = true;", encoding="utf-8")
            app = create_service(
                self.environment(
                    directory,
                    TRADING_WEB_DIST=str(web_dist),
                ),
                provider=FakeProvider(),
                runtime_factory=RuntimeStub,
            )
            with TestClient(app) as client:
                page = client.get("/")
                self.assertEqual(page.status_code, 200)
                self.assertIn("terminal", page.text)
                asset = client.get("/assets/app.js")
                self.assertEqual(asset.status_code, 200)
                self.assertIn("__terminalLoaded", asset.text)

    def test_ready_requires_subscription_confirmation_after_reconnect(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_service(
                self.environment(directory),
                provider=FakeProvider(),
                runtime_factory=SubscriptionRuntimeStub,
            )
            runtime = app.state.trading_runtime
            with TestClient(app) as client:
                app.state.trading_quotes.update(
                    Quote("XAUUSD", D("2000"), D("2001"), datetime.now(timezone.utc))
                )
                waiting = client.get("/ready", headers={"X-Admin-Key": "admin-secret-key-at-least-24-characters"})
                self.assertEqual(waiting.status_code, 503)
                self.assertTrue(waiting.json()["feed_connected"])
                self.assertFalse(waiting.json()["subscription_confirmed"])
                self.assertEqual(
                    waiting.json()["missing_subscription_symbols"], ["XAUUSD"]
                )

                runtime.client.subscription_confirmed = True
                ready = client.get("/ready", headers={"X-Admin-Key": "admin-secret-key-at-least-24-characters"})
                self.assertEqual(ready.status_code, 200)
                self.assertTrue(ready.json()["subscription_confirmed"])
                self.assertEqual(
                    ready.json()["history_backfill"]["pending_symbols"], ["XAUUSD"]
                )

    def test_live_quote_ttl_and_history_backfill_age_are_configured_separately(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_service(
                self.environment(
                    directory,
                    QUOTE_STALE_AFTER_SECONDS="7",
                    BIQUOTE_HISTORY_MAX_AGE_SECONDS="240",
                    BIQUOTE_HISTORY_RETRY_ATTEMPTS="4",
                    BIQUOTE_HISTORY_RETRY_SECONDS="2",
                    BIQUOTE_HISTORY_RETRY_MAX_SECONDS="12",
                ),
                provider=FakeProvider(),
                runtime_factory=RuntimeStub,
            )
            self.assertEqual(
                app.state.trading_quotes._stale_after, D("7")
            )
            self.assertEqual(
                app.state.trading_runtime.kwargs["backfill"].max_age_seconds, 240
            )
            self.assertEqual(
                app.state.trading_runtime.kwargs["backfill_retry_attempts"], 4
            )
            self.assertEqual(
                app.state.trading_runtime.kwargs["backfill_retry_seconds"], 2
            )
            self.assertEqual(
                app.state.trading_runtime.kwargs["backfill_retry_max_seconds"], 12
            )
            with TestClient(app) as client:
                self.assertEqual(client.get("/health", headers={"X-Admin-Key": "admin-secret-key-at-least-24-characters"}).status_code, 200)

    def test_ready_rejects_incomplete_configured_instrument_catalogue(self):
        class IncompleteProvider:
            def fetch_many(self, symbols, *, leverage):
                # Simulate an upstream response that silently omits XAGUSD.
                return FakeProvider().fetch_many(symbols[:-1], leverage=leverage)

        with tempfile.TemporaryDirectory() as directory:
            app = create_service(
                self.environment(directory, BIQUOTE_SYMBOLS="XAUUSD,XAGUSD"),
                provider=IncompleteProvider(),
                runtime_factory=RuntimeStub,
            )
            with TestClient(app) as client:
                now = datetime.now(timezone.utc)
                app.state.trading_quotes.update(
                    Quote("XAUUSD", D("2000"), D("2001"), now)
                )
                app.state.trading_quotes.update(
                    Quote("XAGUSD", D("30"), D("31"), now)
                )

                deadline = time.monotonic() + 2
                ready = client.get("/ready", headers={"X-Admin-Key": "admin-secret-key-at-least-24-characters"})
                while (
                    ready.json().get("catalogue_error") is None
                    and time.monotonic() < deadline
                ):
                    time.sleep(0.01)
                    ready = client.get("/ready", headers={"X-Admin-Key": "admin-secret-key-at-least-24-characters"})

                self.assertEqual(ready.status_code, 503)
                self.assertFalse(ready.json()["catalogue_loaded"])
                self.assertEqual(
                    ready.json()["catalogue_available_symbols"], ["XAUUSD"]
                )
                self.assertEqual(
                    ready.json()["missing_catalogue_symbols"], ["XAGUSD"]
                )
                self.assertIn(
                    "XAGUSD", ready.json()["catalogue_error"]
                )
                self.assertEqual(
                    client.get("/instruments/XAGUSD").status_code, 401
                )

    def test_external_catalogue_timeout_does_not_prevent_api_startup(self):
        class OfflineProvider:
            def fetch_many(self, symbols, *, leverage):
                raise TimeoutError("SSL handshake operation timed out")

        with tempfile.TemporaryDirectory() as directory:
            app = create_service(
                self.environment(directory),
                provider=OfflineProvider(),
                runtime_factory=RuntimeStub,
            )
            with TestClient(app) as client:
                self.assertEqual(client.get("/health", headers={"X-Admin-Key": "admin-secret-key-at-least-24-characters"}).status_code, 200)
                ready = client.get("/ready", headers={"X-Admin-Key": "admin-secret-key-at-least-24-characters"})
                self.assertEqual(ready.status_code, 503)
                self.assertFalse(ready.json()["catalogue_loaded"])
            self.assertEqual(app.state.trading_catalogue.list(), ())

    def test_cors_preflight_allows_only_configured_origin(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_service(
                self.environment(directory, TRADING_CORS_ORIGINS="https://panel.example.test"),
                provider=FakeProvider(), runtime_factory=RuntimeStub,
            )
            with TestClient(app) as client:
                allowed = client.options("/api/demo/account", headers={
                    "Origin": "https://panel.example.test",
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "x-demo-key, x-api-key, x-admin-key, content-type",
                })
                self.assertEqual(allowed.status_code, 200)
                self.assertEqual(
                    allowed.headers.get("access-control-allow-origin"),
                    "https://panel.example.test",
                )
                allowed_headers = allowed.headers.get("access-control-allow-headers", "").lower()
                self.assertIn("x-admin-key", allowed_headers)
                self.assertIn("content-type", allowed_headers)
                blocked = client.options("/api/demo/account", headers={
                    "Origin": "https://attacker.example",
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "x-demo-key",
                })
                self.assertIn(blocked.status_code, {400, 403})
                self.assertNotIn("access-control-allow-origin", blocked.headers)

    def test_browser_websocket_uses_short_lived_ticket_and_allowed_origin(self):
        origin = "https://panel.example.test"
        with tempfile.TemporaryDirectory() as directory:
            app = create_service(
                self.environment(directory, TRADING_CORS_ORIGINS=origin),
                provider=FakeProvider(), runtime_factory=RuntimeStub,
            )
            with TestClient(app) as client:
                created = client.post("/accounts", headers={
                    "X-Admin-Key": "admin-secret-key-at-least-24-characters"
                }, json={"balance": "1000"})
                self.assertEqual(created.status_code, 201, created.text)
                ticket_response = client.post("/ws/ticket", headers={
                    "X-Demo-Key": created.json()["accountKey"]
                })
                self.assertEqual(ticket_response.status_code, 200, ticket_response.text)
                ticket = ticket_response.json()["ticket"]
                with client.websocket_connect(
                    f"/ws/events?ticket={ticket}",
                    headers={"Origin": origin},
                ) as websocket:
                    message = websocket.receive_json()
                    self.assertEqual(message["type"], "ReceiveAccount")

    def test_websocket_rejects_unlisted_browser_origin(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_service(
                self.environment(directory, TRADING_CORS_ORIGINS="https://panel.example.test"),
                provider=FakeProvider(), runtime_factory=RuntimeStub,
            )
            with TestClient(app) as client:
                with self.assertRaises(WebSocketDisconnect) as raised:
                    with client.websocket_connect(
                        "/ws/events", headers={"Origin": "https://attacker.example"}
                    ):
                        pass
                self.assertEqual(raised.exception.code, 1008)

    def test_cors_rejects_wildcard_or_non_origin_values(self):
        with tempfile.TemporaryDirectory() as directory:
            env = self.environment(directory, TRADING_CORS_ORIGINS="*")
            with self.assertRaisesRegex(ValueError, "exact HTTP"):
                create_service(env, provider=FakeProvider(), runtime_factory=RuntimeStub)

    def test_ready_requires_fresh_fx_conversion_for_non_usd_profit_currency(self):
        with tempfile.TemporaryDirectory() as directory:
            env = self.environment(
                directory, BIQUOTE_SYMBOLS="EURJPY", BIQUOTE_FX_SYMBOLS="USDJPY"
            )
            app = create_service(
                env, provider=FakeProvider("JPY"), runtime_factory=RuntimeStub
            )
            with TestClient(app) as client:
                now = datetime.now(timezone.utc)
                app.state.trading_quotes.update(
                    Quote("EURJPY", D("160"), D("160.01"), now)
                )
                app.state.trading_quotes.update(
                    Quote("USDJPY", D("150"), D("150.01"), now)
                )

                waiting = client.get("/ready", headers={"X-Admin-Key": "admin-secret-key-at-least-24-characters"})
                self.assertEqual(waiting.status_code, 503)
                self.assertEqual(waiting.json()["missing_fx_currencies"], ["JPY"])

                app.state.trading_registry.conversion_rates.update(
                    FXRate("USD", "JPY", D("150"), now)
                )
                ready = client.get("/ready", headers={"X-Admin-Key": "admin-secret-key-at-least-24-characters"})
                self.assertEqual(ready.status_code, 200)
                self.assertEqual(ready.json()["missing_fx_currencies"], [])

            app.state.trading_store.close()

    def test_default_quote_stale_ttl_is_five_seconds(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_service(
                self.environment(directory),
                provider=FakeProvider(),
                runtime_factory=RuntimeStub,
            )
            self.assertEqual(app.state.trading_quotes._stale_after, D("5"))
            app.state.trading_store.close()

    def test_requires_explicit_fx_pair_for_non_usd_instrument(self):
        with tempfile.TemporaryDirectory() as directory:
            env = self.environment(directory, BIQUOTE_SYMBOLS="EURJPY")
            app = create_service(
                env, provider=FakeProvider("JPY"), runtime_factory=RuntimeStub
            )
            with TestClient(app) as client:
                deadline = time.monotonic() + 2
                ready = client.get("/ready", headers={"X-Admin-Key": "admin-secret-key-at-least-24-characters"})
                while (
                    ready.json().get("catalogue_error") is None
                    and time.monotonic() < deadline
                ):
                    time.sleep(0.01)
                    ready = client.get("/ready", headers={"X-Admin-Key": "admin-secret-key-at-least-24-characters"})
                self.assertEqual(ready.status_code, 503)
                self.assertFalse(ready.json()["catalogue_loaded"])
                self.assertIn("BIQUOTE_FX_SYMBOLS", ready.json()["catalogue_error"])
            self.assertEqual(app.state.trading_catalogue.list(), ())

    def test_includes_configured_fx_pairs_in_feed_subscriptions(self):
        with tempfile.TemporaryDirectory() as directory:
            env = self.environment(
                directory, BIQUOTE_SYMBOLS="EURJPY", BIQUOTE_FX_SYMBOLS="USDJPY"
            )
            app = create_service(
                env, provider=FakeProvider("JPY"), runtime_factory=RuntimeStub
            )
            self.assertEqual(app.state.trading_runtime.symbols, ("EURJPY", "USDJPY"))
            app.state.trading_store.close()


    def test_accepts_triangulated_fx_conversion_path(self):
        with tempfile.TemporaryDirectory() as directory:
            env = self.environment(
                directory, BIQUOTE_SYMBOLS="EURJPY", BIQUOTE_FX_SYMBOLS="EURGBP,GBPUSD"
            )
            app = create_service(
                env, provider=FakeProvider("EUR"), runtime_factory=RuntimeStub
            )
            self.assertEqual(app.state.trading_runtime.symbols, ("EURJPY", "EURGBP", "GBPUSD"))
            app.state.trading_store.close()

    def test_trade_symbol_can_supply_its_own_fx_conversion(self):
        with tempfile.TemporaryDirectory() as directory:
            env = self.environment(directory, BIQUOTE_SYMBOLS="EURUSD")
            app = create_service(
                env, provider=FakeProvider("EUR"), runtime_factory=RuntimeStub
            )
            self.assertEqual(app.state.trading_runtime.symbols, ("EURUSD",))
            app.state.trading_store.close()

    def test_accepts_triangulated_fx_conversion_symbols(self):
        with tempfile.TemporaryDirectory() as directory:
            env = self.environment(
                directory, BIQUOTE_SYMBOLS="EURJPY", BIQUOTE_FX_SYMBOLS="EURUSD"
            )
            app = create_service(
                env, provider=FakeProvider("JPY"), runtime_factory=RuntimeStub
            )
            self.assertEqual(app.state.trading_runtime.symbols, ("EURJPY", "EURUSD"))
            app.state.trading_store.close()

    def test_forwarded_client_ip_is_used_only_from_trusted_proxy(self):
        with tempfile.TemporaryDirectory() as directory:
            env = self.environment(
                directory, TRADING_TRUSTED_PROXY_CIDRS="10.0.0.0/8"
            )
            app = create_service(env, provider=FakeProvider(), runtime_factory=RuntimeStub)
            with TestClient(app, client=("10.0.0.2", 12345)) as trusted:
                admin = {"X-Admin-Key": "admin-secret-key-at-least-24-characters"}
                for _ in range(20):
                    response = trusted.post(
                        "/accounts", headers={**admin, "X-Forwarded-For": "198.51.100.10"},
                        json={"balance": "1000"},
                    )
                    self.assertEqual(response.status_code, 201, response.text)
                limited = trusted.post(
                    "/accounts", headers={**admin, "X-Forwarded-For": "198.51.100.10"},
                    json={"balance": "1000"},
                )
                self.assertEqual(limited.status_code, 429, limited.text)
                separate = trusted.post(
                    "/accounts", headers={**admin, "X-Forwarded-For": "198.51.100.11"},
                    json={"balance": "1000"},
                )
                self.assertEqual(separate.status_code, 201, separate.text)
            app.state.trading_store.close()

    def test_untrusted_peer_cannot_spoof_forwarded_client_ip(self):
        with tempfile.TemporaryDirectory() as directory:
            env = self.environment(
                directory, TRADING_TRUSTED_PROXY_CIDRS="10.0.0.0/8"
            )
            app = create_service(env, provider=FakeProvider(), runtime_factory=RuntimeStub)
            with TestClient(app, client=("203.0.113.50", 12345)) as untrusted:
                admin = {"X-Admin-Key": "admin-secret-key-at-least-24-characters"}
                for index in range(20):
                    response = untrusted.post(
                        "/accounts",
                        headers={**admin, "X-Forwarded-For": f"198.51.100.{index + 1}"},
                        json={"balance": "1000"},
                    )
                    self.assertEqual(response.status_code, 201, response.text)
                blocked = untrusted.post(
                    "/accounts",
                    headers={**admin, "X-Forwarded-For": "198.51.100.200"},
                    json={"balance": "1000"},
                )
                self.assertEqual(blocked.status_code, 429, blocked.text)
            app.state.trading_store.close()

    def test_required_secrets_fail_fast(self):
        with tempfile.TemporaryDirectory() as directory:
            env = self.environment(directory)
            env["ACCOUNT_KEY_PEPPER"] = "short"
            with self.assertRaisesRegex(ValueError, "ACCOUNT_KEY_PEPPER"):
                create_service(env, provider=FakeProvider(), runtime_factory=RuntimeStub)


if __name__ == "__main__":
    unittest.main()
