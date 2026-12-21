"""Environment-driven ASGI service assembly for the local trading platform."""
from __future__ import annotations

import asyncio
import logging
import os
import ipaddress
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Thread
from typing import Mapping
from urllib.parse import urlparse

from .api import create_app
from .catalogue import BiquoteDemoInstrumentProvider, FXRateBook, InstrumentCatalogue
from .market_data import QuoteStore
from .persistence import SQLiteStateStore
from .registry import AccountRegistry
from .runtime import TradingRuntime
from .signalr import BiquoteHistoryBackfill


logger = logging.getLogger(__name__)


def _required(env: Mapping[str, str], key: str, minimum: int = 1) -> str:
    value = env.get(key, "").strip()
    if len(value) < minimum:
        raise ValueError(f"{key} must be configured with at least {minimum} characters")
    return value


def _csv(env: Mapping[str, str], key: str, *, required: bool = False) -> tuple[str, ...]:
    values = tuple(dict.fromkeys(
        item.strip().upper() for item in env.get(key, "").split(",") if item.strip()
    ))
    if required and not values:
        raise ValueError(f"{key} must contain at least one comma-separated symbol")
    return values


def _has_usd_conversion_path(currency: str, symbols: tuple[str, ...]) -> bool:
    graph: dict[str, set[str]] = {}
    for symbol in symbols:
        if len(symbol) != 6 or not symbol.isalpha():
            continue
        base, quote = symbol[:3], symbol[3:]
        graph.setdefault(base, set()).add(quote)
        graph.setdefault(quote, set()).add(base)
    pending = [currency]
    visited = {currency}
    while pending:
        current = pending.pop()
        if current == "USD":
            return True
        for neighbor in graph.get(current, ()):
            if neighbor not in visited:
                visited.add(neighbor)
                pending.append(neighbor)
    return False


def _env_bool(env: Mapping[str, str], key: str, *, default: bool = False) -> bool:
    raw = env.get(key)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{key} must be a boolean (true/false)")


def _cors_origins(env: Mapping[str, str]) -> tuple[str, ...]:
    origins = tuple(dict.fromkeys(
        item.strip() for item in env.get("TRADING_CORS_ORIGINS", "").split(",") if item.strip()
    ))
    for origin in origins:
        parsed = urlparse(origin)
        normalized = f"{parsed.scheme}://{parsed.netloc}"
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
            or origin != normalized
        ):
            raise ValueError(
                "TRADING_CORS_ORIGINS must contain exact HTTP(S) origins without paths or wildcards"
            )
    return origins


def create_service(
    environ: Mapping[str, str] | None = None,
    *,
    provider=None,
    runtime_factory=TradingRuntime,
    store_factory=SQLiteStateStore,
):
    """Build the catalogue, registry, shared feed runtime and authenticated FastAPI app.

    BIQUOTE_SYMBOLS is the explicit tradeable-symbol list. FX conversion symbols
    are separately configured; the service never guesses a broker's FX symbol.
    """
    env = os.environ if environ is None else environ
    admin_key = _required(env, "TRADING_ADMIN_KEY", 24)
    pepper = _required(env, "ACCOUNT_KEY_PEPPER", 32)
    symbols = _csv(env, "BIQUOTE_SYMBOLS", required=True)
    fx_symbols = _csv(env, "BIQUOTE_FX_SYMBOLS")
    cors_origins = _cors_origins(env)
    cors_allow_localhost = _env_bool(env, "TRADING_CORS_ALLOW_LOCALHOST")
    # The explicitly named development switch enables browser access from any origin.
    cors_allow_all = cors_allow_localhost
    trusted_proxy_cidrs = tuple(
        item.strip() for item in env.get("TRADING_TRUSTED_PROXY_CIDRS", "").split(",") if item.strip()
    )
    # Validate configuration at startup; forwarded headers are ignored unless
    # the immediate TCP peer belongs to one of these explicitly trusted ranges.
    for cidr in trusted_proxy_cidrs:
        ipaddress.ip_network(cidr, strict=False)
    instrument_leverage = int(env.get("BIQUOTE_INSTRUMENT_LEVERAGE", "100"))
    if not 1 <= instrument_leverage <= 1000:
        raise ValueError("BIQUOTE_INSTRUMENT_LEVERAGE must be between 1 and 1000")

    instrument_provider = provider or BiquoteDemoInstrumentProvider(
        base_url=env.get("BIQUOTE_BASE_URL", "https://biquote.io"),
        timeout=float(env.get("BIQUOTE_HTTP_TIMEOUT_SECONDS", "10")),
    )
    # Do not make API availability depend on a successful external TLS handshake.
    # The catalogue starts empty and is populated atomically by the lifespan task.
    catalogue = InstrumentCatalogue()

    # Keep diagnostics for the most recent provider response separate from the
    # installed catalogue: partial metadata is visible for troubleshooting but
    # is never made tradable.
    catalogue_available_symbols: list[str] = []

    # FX validation depends on broker profit-currency metadata, which is not
    # available until the asynchronous catalogue fetch completes.
    configured_rate_symbols = tuple(dict.fromkeys((*symbols, *fx_symbols)))

    database_path = Path(env.get("TRADING_DATABASE_PATH", "data/trading.sqlite3"))
    database_path.parent.mkdir(parents=True, exist_ok=True)
    backup_dir = Path(env.get(
        "TRADING_BACKUP_DIR", str(database_path.parent / "backups")
    ))
    backup_interval = float(env.get("TRADING_BACKUP_INTERVAL_SECONDS", "86400"))
    backup_keep_last = int(env.get("TRADING_BACKUP_KEEP_LAST", "14"))
    backup_retention_days = int(env.get("TRADING_BACKUP_RETENTION_DAYS", "30"))
    if backup_interval <= 0 or backup_keep_last < 1 or backup_retention_days < 0:
        raise ValueError("invalid SQLite backup schedule or retention configuration")
    backup_stop = Event()
    store = store_factory(database_path)
    try:
        fx_rates = FXRateBook(max_age_seconds=env.get("FX_MAX_AGE_SECONDS", "300"))
        registry = AccountRegistry(
            store,
            pepper=pepper,
            conversion_rates=fx_rates,
            default_balance=env.get("TRADING_DEFAULT_BALANCE", "0"),
            max_balance=env.get("TRADING_MAX_BALANCE", "10000000"),
        )
        quotes = QuoteStore(
            stale_after_seconds=env.get("QUOTE_STALE_AFTER_SECONDS", "5"),
            persistence=store,
        )
        feed_symbols = tuple(dict.fromkeys((*symbols, *fx_symbols)))
        runtime = runtime_factory(
            registry,
            feed_symbols,
            quote_store=quotes,
            hub_url=env.get("BIQUOTE_TICK_HUB_URL", "https://biquote.io/hubs/tick"),
            backfill=BiquoteHistoryBackfill(
                base_url=env.get("BIQUOTE_BASE_URL", "https://biquote.io"),
                timeout=float(env.get("BIQUOTE_HTTP_TIMEOUT_SECONDS", "10")),
                max_age_seconds=int(env.get(
                    "BIQUOTE_HISTORY_MAX_AGE_SECONDS", "300"
                )),
            ),
            backfill_retry_attempts=int(env.get("BIQUOTE_HISTORY_RETRY_ATTEMPTS", "3")),
            backfill_retry_seconds=float(env.get("BIQUOTE_HISTORY_RETRY_SECONDS", "5")),
            backfill_retry_max_seconds=float(env.get(
                "BIQUOTE_HISTORY_RETRY_MAX_SECONDS", "60"
            )),
            connect_retry_seconds=float(env.get("BIQUOTE_CONNECT_RETRY_SECONDS", "5")),
        )
        app = create_app(
            None,
            quotes,
            catalogue,
            registry=registry,
            admin_key=admin_key,
            cors_origins=cors_origins,
            cors_allow_localhost=cors_allow_localhost,
            cors_allow_all=cors_allow_all,
            trusted_proxy_cidrs=trusted_proxy_cidrs,
            rate_limit_requests=int(env.get("TRADING_RATE_LIMIT_REQUESTS", "300")),
            admin_rate_limit_requests=int(env.get("TRADING_ADMIN_RATE_LIMIT_REQUESTS", "60")),
            rate_limit_window_seconds=int(env.get("TRADING_RATE_LIMIT_WINDOW_SECONDS", "60")),
            max_request_body_bytes=int(env.get("TRADING_MAX_REQUEST_BODY_BYTES", "1048576")),
        )
        from fastapi.responses import FileResponse, JSONResponse
        from fastapi.staticfiles import StaticFiles

        # In a container build, the React terminal is bundled into the same
        # image and served from the API origin. Local API-only runs remain valid
        # when the frontend build directory is absent.
        web_dist = Path(env.get(
            "TRADING_WEB_DIST",
            str(Path(__file__).resolve().parents[2] / "web" / "dist"),
        ))
        web_index = web_dist / "index.html"
        if web_index.is_file():
            @app.get("/", include_in_schema=False)
            def web_terminal_index():
                return FileResponse(web_index)

            @app.get("/admin", include_in_schema=False)
            def web_admin_index():
                return FileResponse(web_index)

            web_assets = web_dist / "assets"
            if web_assets.is_dir():
                app.mount(
                    "/assets",
                    StaticFiles(directory=str(web_assets)),
                    name="web-terminal-assets",
                )

        @app.get("/ready")
        def readiness():
            current = quotes.snapshot()
            missing_or_stale = [
                symbol for symbol in feed_symbols
                if symbol not in current
                or (current[symbol].stale and current[symbol].market_state != "closed")
            ]
            catalogue_symbols = {item.instrument.symbol for item in catalogue.list()}
            available_symbols = set(app.state.catalogue_available_symbols)
            missing_catalogue_symbols = sorted(set(symbols) - available_symbols)
            catalogue_loaded = set(symbols).issubset(catalogue_symbols)
            missing_fx_currencies = []
            for metadata in catalogue.list(tradable_only=True):
                currency = metadata.instrument.profit_currency
                if currency == "USD":
                    continue
                try:
                    registry.conversion_rates.conversion_rate(currency, "USD")
                except LookupError:
                    missing_fx_currencies.append(currency)
            missing_fx_currencies = sorted(set(missing_fx_currencies))
            # A successful transport handshake is not sufficient: after a
            # reconnect the hub must confirm subscriptions (or deliver live ticks)
            # before readiness can be restored. Keep custom test runtimes that only
            # implement is_started compatible.
            client = getattr(runtime, "client", None)
            feed_connected = getattr(client, "connected", runtime.is_started)
            subscription_confirmed = getattr(
                client, "subscription_confirmed", feed_connected
            )
            subscription_details = {}
            status_reader = getattr(client, "subscription_status", None)
            if callable(status_reader):
                try:
                    subscription_details = status_reader()
                except Exception:
                    logger.exception("Could not read Biquote subscription status")
            missing_subscription = (
                subscription_details.get("missing_symbols", [])
                if isinstance(subscription_details, dict) else []
            )
            backfill_status = {}
            backfill_status_reader = getattr(client, "backfill_status", None)
            if callable(backfill_status_reader):
                try:
                    backfill_status = backfill_status_reader()
                except Exception:
                    logger.exception("Could not read Biquote history backfill status")
            ready = (
                runtime.is_started and feed_connected and subscription_confirmed
                and catalogue_loaded and not missing_catalogue_symbols
                and not missing_fx_currencies and not missing_or_stale
            )
            return JSONResponse(
                status_code=200 if ready else 503,
                content={
                    "status": "ready" if ready else "not_ready",
                    "feed_started": runtime.is_started,
                    "feed_connected": bool(feed_connected),
                    "subscription_confirmed": bool(subscription_confirmed),
                    "subscription_status": subscription_details,
                    "missing_subscription_symbols": missing_subscription,
                    "history_backfill": backfill_status,
                    "catalogue_loaded": catalogue_loaded,
                    "catalogue_available_symbols": sorted(available_symbols),
                    "missing_catalogue_symbols": missing_catalogue_symbols,
                    "missing_fx_currencies": missing_fx_currencies,
                    "catalogue_error": getattr(app.state, "catalogue_error", None),
                    "missing_or_stale_symbols": missing_or_stale,
                },
            )

        app.state.catalogue_available_symbols = catalogue_available_symbols
        app.state.trading_registry = registry
        app.state.trading_quotes = quotes
        app.state.trading_catalogue = catalogue
        app.state.trading_cors_origins = cors_origins
        app.state.trading_runtime = runtime
        app.state.trading_store = store
        original_lifespan = app.router.lifespan_context

        def scheduled_backup_loop():
            while not backup_stop.is_set():
                try:
                    backup_dir.mkdir(parents=True, exist_ok=True)
                    name = datetime.now(timezone.utc).strftime("trading-%Y%m%dT%H%M%SZ.sqlite3")
                    backup_path = store.backup_to(backup_dir / name)
                    cutoff = datetime.now(timezone.utc).timestamp() - backup_retention_days * 86400
                    backups = sorted(
                        (path for path in backup_dir.glob("trading-*.sqlite3") if path.is_file()),
                        key=lambda path: (path.stat().st_mtime, path.name),
                        reverse=True,
                    )
                    for index, path in enumerate(backups):
                        if index >= backup_keep_last and path.stat().st_mtime < cutoff:
                            path.unlink()
                    logger.info("Scheduled SQLite backup created and verified: %s", backup_path)
                except Exception:
                    logger.exception("Scheduled SQLite backup failed; it will retry at the next interval")
                if backup_stop.wait(backup_interval):
                    break

        async def refresh_catalogue_until_available():
            delay = max(0.1, float(env.get("BIQUOTE_CATALOGUE_RETRY_SECONDS", "5")))
            maximum_delay = max(delay, float(env.get("BIQUOTE_CATALOGUE_MAX_RETRY_SECONDS", "60")))
            while True:
                try:
                    items = await asyncio.to_thread(
                        instrument_provider.fetch_many,
                        symbols,
                        leverage=instrument_leverage,
                    )
                    loaded_catalogue = InstrumentCatalogue(items)
                    returned_symbols = {item.instrument.symbol for item in loaded_catalogue.list()}
                    app.state.catalogue_available_symbols = sorted(returned_symbols)
                    missing_symbols = sorted(set(symbols) - returned_symbols)
                    if missing_symbols:
                        raise ValueError(
                            "Biquote instrument catalogue is incomplete; missing configured symbols: "
                            + ", ".join(missing_symbols)
                        )
                    non_usd = sorted({
                        item.instrument.profit_currency
                        for item in loaded_catalogue.list(tradable_only=True)
                        if item.instrument.profit_currency != "USD"
                    })
                    missing_fx = [
                        currency for currency in non_usd
                        if not _has_usd_conversion_path(currency, configured_rate_symbols)
                    ]
                    if missing_fx:
                        raise ValueError(
                            "Configure BIQUOTE_FX_SYMBOLS with a supported USD conversion pair for: "
                            + ", ".join(missing_fx)
                        )
                    catalogue.replace(items)
                    app.state.catalogue_error = None
                    logger.info(
                        "Loaded %d instrument definitions from Biquote: symbols=%s",
                        len(items), ",".join(item.instrument.symbol for item in items),
                    )
                    return
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    app.state.catalogue_error = f"{type(exc).__name__}: {exc}"
                    logger.exception(
                        "Biquote instrument catalogue refresh failed; retrying in %.1fs "
                        "(error=%s: %s)",
                        delay, type(exc).__name__, exc,
                    )
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, maximum_delay)

        @asynccontextmanager
        async def service_lifespan(application):
            catalogue_task = None
            backup_thread = None
            try:
                async with original_lifespan(application):
                    started = False
                    try:
                        logger.info("Starting Biquote trading service")
                        runtime.start()
                        started = True
                        backup_stop.clear()
                        backup_thread = Thread(
                            target=scheduled_backup_loop,
                            name="sqlite-scheduled-backup",
                            daemon=True,
                        )
                        backup_thread.start()
                        logger.info(
                            "Scheduled SQLite backups enabled: interval=%.0fs directory=%s",
                            backup_interval, backup_dir,
                        )
                        logger.info("Trading runtime started; waiting for fresh market data and instrument catalogue")
                        catalogue_task = asyncio.create_task(
                            refresh_catalogue_until_available(),
                            name="biquote-instrument-catalogue",
                        )
                        yield
                    finally:
                        if catalogue_task is not None:
                            catalogue_task.cancel()
                            try:
                                await catalogue_task
                            except asyncio.CancelledError:
                                pass
                        backup_stop.set()
                        if backup_thread is not None:
                            backup_thread.join()
                        if started:
                            runtime.stop()
                        logger.info("Biquote trading service shutdown complete")
            finally:
                store.close()

        app.router.lifespan_context = service_lifespan
        return app
    except Exception:
        store.close()
        raise
