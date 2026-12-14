#!/usr/bin/env python3
"""Read-only smoke tests for an existing Biquote Demo Trading account.

Required environment:
  BIQUOTE_DEMO_KEY  Existing account's X-Demo-Key value.

Optional:
  BIQUOTE_BASE_URL  Defaults to https://biquote.io
  BIQUOTE_TEST_SYMBOL  If set, also checks the instrument lookup.
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BASE_URL = os.getenv("BIQUOTE_BASE_URL", "https://biquote.io").rstrip("/")
DEMO_KEY = os.getenv("BIQUOTE_DEMO_KEY", "").strip()
SYMBOL = os.getenv("BIQUOTE_TEST_SYMBOL", "").strip()


class DemoApi:
    def get(self, path: str, *, key: str | None = DEMO_KEY):
        headers = {"Accept": "application/json"}
        if key:
            headers["X-Demo-Key"] = key
        request = Request(BASE_URL + path, headers=headers, method="GET")
        try:
            with urlopen(request, timeout=20) as response:
                raw = response.read()
                status = response.status
        except HTTPError as exc:
            raw = exc.read()
            status = exc.code
        except URLError as exc:
            raise AssertionError(f"Network error for GET {path}: {exc}") from exc

        body = None
        if raw:
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise AssertionError(f"GET {path} returned non-JSON content (HTTP {status})") from exc
        return status, body


@unittest.skipUnless(DEMO_KEY, "Credentialed live Biquote smoke tests require BIQUOTE_DEMO_KEY")
class ExistingAccountReadOnlySmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not DEMO_KEY:
            raise RuntimeError("BIQUOTE_DEMO_KEY is required; set it to the existing demo account key.")
        cls.api = DemoApi()

    def assert_json_success(self, path: str):
        status, body = self.api.get(path)
        self.assertEqual(status, 200, f"GET {path}: expected HTTP 200, got {status}")
        self.assertIsNotNone(body, f"GET {path}: expected a JSON response body")
        return body

    def test_account_summary(self):
        body = self.assert_json_success("/api/demo/account")
        self.assertIsInstance(body, dict, "Account summary must be a JSON object")
        for field in ("balance", "equity", "leverage", "currency"):
            self.assertIn(field, body, f"Account summary missing documented field: {field}")

    def test_positions_list(self):
        self.assert_json_success("/api/demo/positions")

    def test_orders_list(self):
        self.assert_json_success("/api/demo/orders")

    def test_history_list(self):
        self.assert_json_success("/api/demo/history")

    def test_missing_demo_key_is_rejected(self):
        status, _ = self.api.get("/api/demo/account", key=None)
        self.assertIn(status, (401, 403), f"Missing X-Demo-Key should be rejected, got HTTP {status}")

    @unittest.skipUnless(SYMBOL, "Set BIQUOTE_TEST_SYMBOL to enable instrument lookup")
    def test_instrument_lookup(self):
        from urllib.parse import quote
        status, body = self.api.get("/api/demo/instruments/" + quote(SYMBOL, safe=""), key=None)
        self.assertEqual(status, 200, f"Instrument lookup expected HTTP 200, got {status}")
        self.assertIsNotNone(body, "Instrument lookup expected a JSON response body")


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False)
    sys.exit(0 if result.result.wasSuccessful() else 1)
