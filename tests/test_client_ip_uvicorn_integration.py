"""Real TCP/Uvicorn regression tests for client-IP quota enforcement.

The service, FastAPI middleware, Uvicorn server and TCP sockets are real.
Only Biquote's external catalogue/feed are replaced with deterministic stubs.
"""
from __future__ import annotations

import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

import httpx
import uvicorn

from biquote_trading.catalogue import InstrumentMetadata
from biquote_trading.domain import Instrument
from biquote_trading.runtime import TradingRuntime
from biquote_trading.service import create_service


ADMIN_KEY = "ip-integration-admin-key-at-least-24-chars"
PEPPER = "ip-integration-pepper-at-least-32-characters"
SYMBOLS = ("BTCUSD",)


class FakeProvider:
    def fetch_many(self, symbols, *, leverage):
        return tuple(
            InstrumentMetadata(
                Instrument(symbol, "100", "USD", "0.01", "0.01", "1000", 2),
                "integration-fixture",
                True,
                leverage,
            )
            for symbol in symbols
        )


class FakeRuntime:
    def __init__(self, registry, symbols, **kwargs):
        self.registry = registry
        self.symbols = symbols
        self.is_started = False

    def start(self):
        self.is_started = True

    def stop(self):
        self.is_started = False


class RunningService:
    def __init__(self, *, proxy_headers: bool, trusted_cidrs: str = ""):
        self.temp = tempfile.TemporaryDirectory()
        self.socket = socket.socket()
        self.socket.bind(("127.0.0.1", 0))
        self.port = self.socket.getsockname()[1]
        self.socket.close()
        env = {
            "TRADING_ADMIN_KEY": ADMIN_KEY,
            "ACCOUNT_KEY_PEPPER": PEPPER,
            "BIQUOTE_SYMBOLS": ",".join(SYMBOLS),
            "TRADING_DATABASE_PATH": str(Path(self.temp.name) / "accounts.sqlite3"),
            "TRADING_TRUSTED_PROXY_CIDRS": trusted_cidrs,
            "BIQUOTE_CATALOGUE_RETRY_SECONDS": "1",
        }
        self.app = create_service(
            env,
            provider=FakeProvider(),
            runtime_factory=FakeRuntime,
        )
        self.server = uvicorn.Server(uvicorn.Config(
            self.app,
            host="127.0.0.1",
            port=self.port,
            log_level="critical",
            lifespan="on",
            proxy_headers=proxy_headers,
            forwarded_allow_ips="*" if proxy_headers else "",
        ))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started and time.monotonic() < deadline:
            if not self.thread.is_alive():
                raise RuntimeError("Uvicorn exited before startup")
            time.sleep(0.01)
        if not self.server.started:
            raise TimeoutError("Uvicorn did not start")
        self.client = httpx.Client(
            base_url=f"http://127.0.0.1:{self.port}",
            headers={"X-Admin-Key": ADMIN_KEY},
            timeout=5,
        )

    def close(self):
        self.client.close()
        self.server.should_exit = True
        self.thread.join(timeout=10)
        self.temp.cleanup()

    def create(self, forwarded_for: str | None = None):
        headers = {}
        if forwarded_for is not None:
            headers["X-Forwarded-For"] = forwarded_for
        return self.client.post("/accounts", headers=headers, json={"balance": "1000"})


class ClientIpQuotaIntegrationTests(unittest.TestCase):
    def test_one_ip_is_limited_to_twenty_even_with_spoofed_forwarded_headers(self):
        service = RunningService(proxy_headers=False)
        try:
            for index in range(20):
                response = service.create(f"198.51.100.{index + 1}")
                self.assertEqual(response.status_code, 201, response.text)
            blocked = service.create("203.0.113.250")
            self.assertEqual(blocked.status_code, 429, blocked.text)
        finally:
            service.close()

    def test_trusted_proxy_forwarded_client_ips_are_honored(self):
        service = RunningService(
            proxy_headers=False,
            trusted_cidrs="127.0.0.0/8",
        )
        try:
            for index in range(21):
                response = service.create(f"198.51.100.{index + 1}")
                self.assertEqual(response.status_code, 201, response.text)
        finally:
            service.close()

    def test_negative_control_reproduces_uvicorn_proxy_header_rewrite(self):
        # Deliberate negative control: with proxy_headers=True and a permissive
        # forwarded-allow list, Uvicorn rewrites request.client before our
        # trusted-proxy policy runs. Distinct spoofed XFF values evade the quota.
        service = RunningService(proxy_headers=True)
        try:
            for index in range(21):
                response = service.create(f"198.51.100.{index + 1}")
                self.assertEqual(response.status_code, 201, response.text)
        finally:
            service.close()


if __name__ == "__main__":
    unittest.main()
