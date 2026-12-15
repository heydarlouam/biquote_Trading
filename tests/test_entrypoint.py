"""Tests for the supported executable entry point."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from biquote_trading import __main__ as entrypoint


class EntrypointTests(unittest.TestCase):
    def test_uvicorn_does_not_rewrite_peer_before_trusted_proxy_validation(self):
        with patch.dict(os.environ, {"TRADING_HOST": "127.0.0.1", "TRADING_PORT": "8123"}, clear=True):
            with patch.object(entrypoint.uvicorn, "run") as run:
                entrypoint.main()

        self.assertEqual(run.call_args.kwargs["host"], "127.0.0.1")
        self.assertEqual(run.call_args.kwargs["port"], 8123)
        self.assertIs(run.call_args.kwargs["proxy_headers"], False)
        self.assertEqual(run.call_args.kwargs["workers"], 1)


if __name__ == "__main__":
    unittest.main()
