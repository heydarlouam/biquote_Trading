"""Run the trading service as a single-process Uvicorn application."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
import uvicorn


def main() -> None:
    env_file = ".env" if Path(".env").is_file() else None
    if env_file is not None:
        load_dotenv(env_file, override=False)
    uvicorn.run(
        "biquote_trading.asgi:app",
        host=os.environ.get("TRADING_HOST", "127.0.0.1"),
        port=int(os.environ.get("TRADING_PORT", "8000")),
        env_file=env_file,
        workers=1,
        access_log=False,
        # Keep the TCP peer intact so the application can enforce its own
        # TRADING_TRUSTED_PROXY_CIDRS policy before trusting X-Forwarded-For.
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
