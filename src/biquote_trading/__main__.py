"""Run the trading service as a single-process Uvicorn application."""
from __future__ import annotations

import os
from pathlib import Path

import uvicorn


def main() -> None:
    env_file = ".env" if Path(".env").is_file() else None
    uvicorn.run(
        "biquote_trading.asgi:app",
        host=os.environ.get("TRADING_HOST", "127.0.0.1"),
        port=int(os.environ.get("TRADING_PORT", "8000")),
        env_file=env_file,
        workers=1,
    )


if __name__ == "__main__":
    main()
