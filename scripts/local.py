#!/usr/bin/env python3
"""Prepare an isolated local environment and start the Biquote demo trading API."""
from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
ENV_FILE = ROOT / ".env"


def version_ok(executable: str) -> bool:
    result = subprocess.run(
        [executable, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
        capture_output=True, text=True, check=True,
    )
    major, minor = (int(part) for part in result.stdout.strip().split("."))
    return (major, minor) >= (3, 12)


def choose_python() -> str:
    candidates = [sys.executable, shutil.which("python3.12"), shutil.which("python3")]
    seen: set[str] = set()
    for candidate in candidates:
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        try:
            if version_ok(candidate):
                return candidate
        except (OSError, subprocess.CalledProcessError, ValueError):
            pass
    raise SystemExit("Python 3.12+ is required. Install Python 3.12 and rerun: python3.12 scripts/local.py")


def configure_env() -> None:
    if not ENV_FILE.exists():
        shutil.copyfile(ROOT / ".env.example", ENV_FILE)
        print("Created .env from .env.example")

    lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
    required = {
        "TRADING_ADMIN_KEY": secrets.token_hex(32),
        "ACCOUNT_KEY_PEPPER": secrets.token_hex(32),
    }
    found: set[str] = set()
    updated: list[str] = []
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            if key in required:
                found.add(key)
                if not value.strip() or value.startswith("replace-with-"):
                    line = f"{key}={required[key]}"
        updated.append(line)
    for key, value in required.items():
        if key not in found:
            updated.append(f"{key}={value}")
    ENV_FILE.write_text("\n".join(updated) + "\n", encoding="utf-8")
    print("Local secrets are configured in .env (never commit or share this file).")


def main() -> None:
    os.chdir(ROOT)
    base_python = choose_python()
    if not VENV.exists():
        print(f"Creating virtual environment with {base_python}")
        venv.EnvBuilder(with_pip=True).create(VENV)

    python = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    configure_env()

    print("Installing project and runtime dependencies...")
    subprocess.run(
        [str(python), "-m", "pip", "install", "--upgrade", "pip"],
        cwd=ROOT, check=True,
    )
    subprocess.run(
        [str(python), "-m", "pip", "install", "-e", ".[market-data,api]"],
        cwd=ROOT, check=True,
    )

    host = "127.0.0.1"
    port = 8000
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith("TRADING_HOST="):
                host = line.split("=", 1)[1].strip() or host
            elif line.startswith("TRADING_PORT="):
                try:
                    port = int(line.split("=", 1)[1].strip())
                except ValueError as exc:
                    raise SystemExit("TRADING_PORT in .env must be an integer") from exc
    if not 1 <= port <= 65535:
        raise SystemExit("TRADING_PORT in .env must be between 1 and 65535")

    print(f"\\nStarting local trading API at http://{host}:{port}")
    print("Wait for GET /ready to return HTTP 200 before placing test orders.")
    print("Press Ctrl+C to stop. Local account data is stored under data/.\n")
    try:
        subprocess.run([str(python), "-m", "biquote_trading"], cwd=ROOT, check=True)
    except subprocess.CalledProcessError as exc:
        raise SystemExit(
            f"Trading service exited with status {exc.returncode}. "
            "Review the service logs; readiness requires complete Biquote instrument "
            "metadata, confirmed subscriptions, and fresh quotes for every configured symbol."
        ) from None


if __name__ == "__main__":
    main()
