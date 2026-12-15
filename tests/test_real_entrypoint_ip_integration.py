"""Subprocess/TCP regression for the supported python -m entrypoint.

The real __main__, Uvicorn process, ASGI app, middleware and TCP peer are used.
Only the external Biquote catalogue/feed integrations are replaced in the child
process through tests/fixtures/sitecustomize.py.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import httpx


ADMIN_KEY = "entrypoint-integration-admin-key-at-least-24-chars"
PEPPER = "entrypoint-integration-pepper-at-least-32-characters"
ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src"
FIXTURES = ROOT / "tests" / "fixtures"


class RealEntrypointIpQuotaTests(unittest.TestCase):
    def test_python_module_entrypoint_enforces_twenty_accounts_per_tcp_peer(self):
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "entrypoint.sqlite3"
            with socket.socket() as reservation:
                reservation.bind(("127.0.0.1", 0))
                port = reservation.getsockname()[1]

            env = os.environ.copy()
            env.update({
                "TRADING_HOST": "127.0.0.1",
                "TRADING_PORT": str(port),
                "TRADING_ADMIN_KEY": ADMIN_KEY,
                "ACCOUNT_KEY_PEPPER": PEPPER,
                "BIQUOTE_SYMBOLS": "BTCUSD",
                "TRADING_DATABASE_PATH": str(database),
                "TRADING_TRUSTED_PROXY_CIDRS": "",
                "PYTHONPATH": os.pathsep.join(
                    [str(FIXTURES), str(SOURCE), env.get("PYTHONPATH", "")]
                ).rstrip(os.pathsep),
            })

            process = subprocess.Popen(
                [sys.executable, "-m", "biquote_trading"],
                cwd=temporary,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            client = httpx.Client(
                base_url=f"http://127.0.0.1:{port}",
                headers={"X-Admin-Key": ADMIN_KEY},
                timeout=3,
            )
            try:
                deadline = time.monotonic() + 15
                last_error = None
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        stderr = process.stderr.read() if process.stderr else ""
                        self.fail(
                            "python -m biquote_trading exited before HTTP startup "
                            f"(exit={process.returncode}): {stderr}"
                        )
                    try:
                        health = client.get("/health")
                        if health.status_code == 200:
                            break
                    except httpx.HTTPError as exc:
                        last_error = exc
                    time.sleep(0.05)
                else:
                    self.fail(f"entrypoint did not become healthy: {last_error!r}")

                for index in range(20):
                    response = client.post(
                        "/accounts",
                        headers={"X-Forwarded-For": f"198.51.100.{index + 1}"},
                        json={"balance": "1000"},
                    )
                    self.assertEqual(response.status_code, 201, response.text)

                blocked = client.post(
                    "/accounts",
                    headers={"X-Forwarded-For": "203.0.113.250"},
                    json={"balance": "1000"},
                )
                self.assertEqual(
                    blocked.status_code,
                    429,
                    "the real module entrypoint must ignore spoofed X-Forwarded-For "
                    "from an untrusted TCP peer",
                )
            finally:
                client.close()
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                if process.stderr:
                    process.stderr.close()


    def test_python_module_entrypoint_honors_trusted_proxy_client_ips(self):
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "trusted-proxy-entrypoint.sqlite3"
            with socket.socket() as reservation:
                reservation.bind(("127.0.0.1", 0))
                port = reservation.getsockname()[1]

            env = os.environ.copy()
            env.update({
                "TRADING_HOST": "127.0.0.1",
                "TRADING_PORT": str(port),
                "TRADING_ADMIN_KEY": ADMIN_KEY,
                "ACCOUNT_KEY_PEPPER": PEPPER,
                "BIQUOTE_SYMBOLS": "BTCUSD",
                "TRADING_DATABASE_PATH": str(database),
                # The test connects from loopback, acting as the trusted proxy.
                "TRADING_TRUSTED_PROXY_CIDRS": "127.0.0.0/8",
                "PYTHONPATH": os.pathsep.join(
                    [str(FIXTURES), str(SOURCE), env.get("PYTHONPATH", "")]
                ).rstrip(os.pathsep),
            })

            process = subprocess.Popen(
                [sys.executable, "-m", "biquote_trading"],
                cwd=temporary,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            client = httpx.Client(
                base_url=f"http://127.0.0.1:{port}",
                headers={"X-Admin-Key": ADMIN_KEY},
                timeout=3,
            )
            try:
                deadline = time.monotonic() + 15
                last_error = None
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        stderr = process.stderr.read() if process.stderr else ""
                        self.fail(
                            "python -m biquote_trading exited before HTTP startup "
                            f"(exit={process.returncode}): {stderr}"
                        )
                    try:
                        health = client.get("/health")
                        if health.status_code == 200:
                            break
                    except httpx.HTTPError as exc:
                        last_error = exc
                    time.sleep(0.05)
                else:
                    self.fail(f"entrypoint did not become healthy: {last_error!r}")

                # Each distinct forwarded client IP gets its own quota bucket.
                for index in range(21):
                    response = client.post(
                        "/accounts",
                        headers={"X-Forwarded-For": f"198.51.100.{index + 1}"},
                        json={"balance": "1000"},
                    )
                    self.assertEqual(
                        response.status_code,
                        201,
                        f"trusted forwarded client {index + 1} was rejected: {response.text}",
                    )
            finally:
                client.close()
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                if process.stderr:
                    process.stderr.close()


if __name__ == "__main__":
    unittest.main()
