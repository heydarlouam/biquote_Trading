"""Run the trading service as a single-process Uvicorn application."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv
import uvicorn


def main() -> None:
    env_file = ".env" if Path(".env").is_file() else None
    if env_file is not None:
        load_dotenv(env_file, override=False)
    log_level = os.environ.get("TRADING_LOG_LEVEL", "INFO").upper()
    if log_level not in {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}:
        raise ValueError("TRADING_LOG_LEVEL must be CRITICAL, ERROR, WARNING, INFO or DEBUG")
    logging.basicConfig(
        level=getattr(logging, log_level),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
        force=True,
    )
    uvicorn.run(
        "biquote_trading.asgi:app",
        host=os.environ.get("TRADING_HOST", "127.0.0.1"),
        port=int(os.environ.get("TRADING_PORT", "8000")),
        env_file=env_file,
        workers=1,
        access_log=False,
        # Keep the application diagnostics configured above as the single log format.
        log_config=None,
        # Keep the TCP peer intact so the application can enforce its own
        # TRADING_TRUSTED_PROXY_CIDRS policy before trusting X-Forwarded-For.
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
