"""Optional authenticated FastAPI adapter for local single- and multi-account demo trading.

The transport is deliberately thin: all mutations delegate to TradingEngine.
Numeric financial values are normalized to Decimal; decimal strings are recommended when clients need exact representation.
"""
import asyncio
import hashlib
import logging
import hmac
import ipaddress
import secrets
import time
from threading import RLock
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation
from typing import Literal

from .auth import AuthError, AuthService
from .accounts import AccountSettings
from .catalogue import InstrumentCatalogue
from .domain import Side, decimal_value
from .market_data import QuoteStore
from .orders import OrderRequest, OrderType
from .registry import AccountLimitError
from .valuation import calculate_margin, calculate_position_pnl

logger = logging.getLogger(__name__)


class _EngineProxy:
    def __init__(self):
        self._current = ContextVar("biquote_current_engine", default=None)

    def bind_token(self, engine):
        return self._current.set(engine)

    def unbind(self, token):
        self._current.reset(token)

    @property
    def current(self):
        return self._current.get()

    def __getattr__(self, name):
        current = self._current.get()
        if current is None:
            raise RuntimeError("no account is bound to this request")
        return getattr(current, name)


def create_app(engine, quote_store: QuoteStore, catalogue: InstrumentCatalogue, *,
               api_key: str | None = None, registry=None, admin_key: str | None = None,
               cors_origins: tuple[str, ...] | None = (),
               cors_allow_localhost: bool = False,
               cors_allow_all: bool = False,
               trusted_proxy_cidrs: tuple[str, ...] = (),
               rate_limit_requests: int = 300,
               admin_rate_limit_requests: int = 60,
               rate_limit_window_seconds: int = 60,
               max_request_body_bytes: int = 1_048_576):
    try:
        from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
        from fastapi.middleware.cors import CORSMiddleware
        from fastapi.responses import JSONResponse, Response
        from starlette.routing import Match
        from pydantic import BaseModel, ConfigDict, Field, StrictStr
    except ImportError as exc:
        raise RuntimeError("Install the optional API dependencies with pip install -e '.[api]'") from exc

    trusted_proxy_networks = tuple(
        ipaddress.ip_network(value, strict=False) for value in trusted_proxy_cidrs
    )

    def is_allowed_origin(origin: str) -> bool:
        if cors_allow_all:
            return True
        if origin in (cors_origins or ()):
            return True
        if not cors_allow_localhost:
            return False
        from urllib.parse import urlsplit
        try:
            parsed = urlsplit(origin)
            # Only plain HTTP loopback origins are enabled in development.
            # Reject credentials, paths, query strings, fragments and bad ports.
            return (
                parsed.scheme == "http"
                and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
                and parsed.username is None
                and parsed.password is None
                and parsed.path == ""
                and parsed.query == ""
                and parsed.fragment == ""
                and parsed.port is not None
                and 1 <= parsed.port <= 65535
                and origin == f"http://{parsed.netloc}"
            )
        except ValueError:
            return False

    def resolve_client_ip(request):
        peer = request.client.host if request.client is not None else None
        if not peer:
            return None
        try:
            peer_ip = ipaddress.ip_address(peer)
        except ValueError:
            return peer
        if not any(peer_ip in network for network in trusted_proxy_networks):
            return peer_ip.compressed
        forwarded = request.headers.get("x-forwarded-for", "")
        if not forwarded:
            return peer_ip.compressed
        try:
            chain = [ipaddress.ip_address(item.strip()) for item in forwarded.split(",")]
        except ValueError:
            return peer_ip.compressed
        current = peer_ip
        for candidate in reversed(chain):
            if not any(current in network for network in trusted_proxy_networks):
                break
            current = candidate
        return current.compressed

    if registry is None:
        if not api_key or len(api_key) < 24:
            raise ValueError("api_key must be a non-empty secret of at least 24 characters")
    elif not admin_key or len(admin_key) < 24:
        raise ValueError("admin_key must be a non-empty secret of at least 24 characters")
    else:
        registry.sweep_expired_accounts()
        engine = _EngineProxy()

    class StrictBody(BaseModel):
        model_config = ConfigDict(extra="forbid", populate_by_name=True)

    class AuthRegisterBody(StrictBody):
        email: StrictStr
        full_name: StrictStr = Field(alias="fullName")
        password: StrictStr

    class AdminRegisterBody(AuthRegisterBody):
        admin_key: StrictStr = Field(alias="adminKey")

    class AuthLoginBody(StrictBody):
        email: StrictStr
        password: StrictStr

    class AuthRefreshBody(StrictBody):
        refresh_token: StrictStr = Field(alias="refreshToken")

    class AuthLogoutBody(StrictBody):
        refresh_token: StrictStr | None = Field(default=None, alias="refreshToken")

    class AuthRateLimitBody(StrictBody):
        p_identifier: StrictStr
        p_type: StrictStr
        p_max_attempts: int
        p_window_minutes: int

    class ProfileUpdateBody(StrictBody):
        full_name: StrictStr

    class CreateAccountBody(StrictBody):
        balance: StrictStr | Decimal | None = None
        leverage: int = 300
        stop_out_level: StrictStr | Decimal = Field(default="0", alias="stopOutLevel")
        margin_call_level: StrictStr | Decimal = Field(default="0", alias="marginCallLevel")
        name: str | None = None
        currency: str = "USD"

    class PlaceOrderBody(StrictBody):
        symbol: str
        side: Literal["buy", "sell"]
        type: Literal["market", "limit", "stop"] = "market"
        volume: StrictStr | Decimal
        price: StrictStr | Decimal | None = None
        stop_loss: StrictStr | Decimal | None = Field(default=None, alias="stopLoss")
        take_profit: StrictStr | Decimal | None = Field(default=None, alias="takeProfit")
        comment: str = ""

    class ModifyOrderBody(StrictBody):
        price: StrictStr | Decimal | None = None
        volume: StrictStr | Decimal | None = None
        stop_loss: StrictStr | Decimal | None = Field(default=None, alias="stopLoss")
        take_profit: StrictStr | Decimal | None = Field(default=None, alias="takeProfit")

    class ModifyPositionBody(StrictBody):
        stop_loss: StrictStr | Decimal | None = Field(default=None, alias="stopLoss")
        take_profit: StrictStr | Decimal | None = Field(default=None, alias="takeProfit")

    class ClosePositionBody(StrictBody):
        volume: StrictStr | Decimal | None = None

    class ResetAccountBody(StrictBody):
        balance: StrictStr | Decimal | None = None

    class BalanceAdjustmentBody(StrictBody):
        amount: StrictStr | Decimal
        operation: Literal["credit", "debit"]

    class UpdateAccountBody(StrictBody):
        leverage: int | None = None
        stop_out_level: StrictStr | Decimal | None = Field(default=None, alias="stopOutLevel")
        margin_call_level: StrictStr | Decimal | None = Field(default=None, alias="marginCallLevel")
        name: str | None = None

    class WalletCreateBody(StrictBody):
        name: StrictStr
        currency: StrictStr
        network: StrictStr
        wallet_address: StrictStr
        image_url: StrictStr | None = None
        is_active: bool = True
        display_order: int = 0

    class WalletUpdateBody(StrictBody):
        name: StrictStr | None = None
        currency: StrictStr | None = None
        network: StrictStr | None = None
        wallet_address: StrictStr | None = None
        image_url: StrictStr | None = None
        is_active: bool | None = None
        display_order: int | None = None

    class CreateTicketBody(StrictBody):
        subject: StrictStr
        category: Literal['general','deposit','withdrawal','verification','security','other']
        message: StrictStr

    class TicketMessageBody(StrictBody):
        message: StrictStr

    class TicketStatusBody(StrictBody):
        status: Literal['in_progress','closed']
    class DepositTransactionBody(StrictBody):
        wallet_id: StrictStr
        amount: StrictStr | Decimal

    class WithdrawalTransactionBody(StrictBody):
        wallet_id: StrictStr
        amount: StrictStr | Decimal
        destination_address: StrictStr

    class DepositHashBody(StrictBody):
        tx_hash: StrictStr

    class AdminTransactionStatusBody(StrictBody):
        status: Literal["processing", "completed", "rejected"]

    app = FastAPI(title="Local Demo Trading API", version="0.1.0")
    if min(rate_limit_requests, admin_rate_limit_requests, rate_limit_window_seconds) < 1:
        raise ValueError("rate-limit settings must be positive")
    if max_request_body_bytes < 1:
        raise ValueError("max_request_body_bytes must be positive")
    rate_buckets: dict[tuple[str, str], list[float]] = {}
    rate_lock = RLock()

    def audit_admin(action: str, request: Request, *, account_id: str | None = None,
                    outcome: str = "success", details: dict | None = None) -> None:
        if registry is None:
            return
        try:
            registry.store.record_admin_audit(
                action, account_id=account_id, source_ip=resolve_client_ip(request),
                outcome=outcome, details=details,
            )
        except Exception:
            # Never include credentials in audit details or fallback logs.
            logger.exception("Could not persist administrator audit event: action=%s", action)
    if cors_origins or cors_allow_localhost or cors_allow_all:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cors_origins or ()),
            allow_origin_regex=(
                ".*" if cors_allow_all else (
                    r"^http://(?:localhost|127\.0\.0\.1|\[::1\]):[1-9][0-9]{0,4}$"
                    if cors_allow_localhost else None
                )
            ),
            allow_credentials=False,
            allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=[
                "Accept", "Authorization", "Content-Type",
                "X-API-Key", "X-Demo-Key", "X-Admin-Key", "Idempotency-Key",
            ],
        )

    auth_service = AuthService(registry.store.path, admin_key) if registry is not None else None
    if registry is not None:
        @app.middleware("http")
        async def bind_account(request, call_next):
            # Preserve normal 404/405 responses, but still rate-limit unknown paths.
            # This prevents unauthenticated 404 floods from bypassing per-IP limits.
            route_matches = any(
                route.matches(request.scope)[0] is Match.FULL for route in app.router.routes
            )
            # Resolve the path before classifying wallet/admin routes below.
            path = request.url.path
            admin_prefixes = (
                "/accounts", "/api/demo/accounts", "/admin", "/api/demo/admin",
                "/health", "/api/demo/health", "/ready",
            )
            wallet_admin_write = (
                path in {"/wallets", "/api/demo/wallets"}
                and request.method in {"POST", "PATCH", "DELETE"}
            ) or (
                path.startswith("/wallets/") or path.startswith("/api/demo/wallets/")
            )
            is_admin_route = any(
                request.url.path == prefix and request.method in {"GET", "POST", "PATCH", "DELETE"}
                for prefix in admin_prefixes
            ) or any(
                request.url.path.startswith(prefix + "/") and request.method in {"GET", "POST", "PATCH", "DELETE"}
                for prefix in admin_prefixes
            )
            is_admin_route = is_admin_route or wallet_admin_write
            if request.method == "OPTIONS":
                origin = request.headers.get("origin")
                if not origin:
                    return await call_next(request)
                if not is_allowed_origin(origin):
                    return Response(status_code=403)
                allowed_methods = {"GET", "POST", "PATCH", "DELETE", "OPTIONS"}
                requested_method = request.headers.get("access-control-request-method", "").upper()
                if requested_method and requested_method not in allowed_methods:
                    return Response(status_code=405)
                allowed_headers = {
                    "accept", "authorization", "content-type", "x-api-key",
                    "x-demo-key", "x-admin-key", "idempotency-key",
                }
                requested_headers = {
                    item.strip().lower()
                    for item in request.headers.get("access-control-request-headers", "").split(",")
                    if item.strip()
                }
                if not requested_headers.issubset(allowed_headers):
                    return Response(status_code=400)
                return Response(status_code=200, headers={
                    "Access-Control-Allow-Origin": origin,
                    "Access-Control-Allow-Methods": ", ".join(sorted(allowed_methods)),
                    "Access-Control-Allow-Headers": ", ".join(sorted(requested_headers)),
                    "Access-Control-Max-Age": "600",
                    "Vary": "Origin",
                })
            # Only the web shell and its static assets are unauthenticated.
            # Every business/API endpoint requires a user or administrator identity.
            # Serve the admin SPA shell publicly; the admin API beneath
            # /admin/* remains protected by the administrator role check.
            is_public_route = (
                path in {"/", "/admin", "/assets"} or path.startswith("/assets/")
            )
            is_auth_route = path in {
                "/auth/register", "/auth/admin/register", "/auth/login",
                "/auth/refresh", "/auth/logout", "/auth/rate-limit",
            }
            is_identity_route = path == "/auth/me"
            is_wallet_public_read = request.method == "GET" and path in {
                "/wallets", "/api/demo/wallets"
            }
            user_routes = {
                ("GET", "/quotes"), ("GET", "/api/demo/quotes"),
                ("GET", "/account"), ("GET", "/api/demo/account"),
                ("GET", "/profile"), ("PATCH", "/profile"),
                ("GET", "/instruments"), ("GET", "/api/demo/instruments"),
                ("GET", "/orders"), ("GET", "/api/demo/orders"),
                ("POST", "/orders"), ("POST", "/api/demo/orders"),
                ("GET", "/positions"), ("GET", "/api/demo/positions"),
                ("POST", "/positions/close-all"), ("POST", "/api/demo/positions/close-all"),
                ("GET", "/history"), ("GET", "/api/demo/history"),
                ("GET", "/tickets"), ("GET", "/api/demo/tickets"),
                ("GET", "/ticket-messages"), ("GET", "/api/demo/ticket-messages"),
                ("POST", "/tickets"), ("POST", "/api/demo/tickets"),
                ("GET", "/tickets/{ticket_id}/messages"),
                ("POST", "/tickets/{ticket_id}/messages"),
                ("GET", "/transactions"), ("GET", "/api/demo/transactions"),
                ("POST", "/transactions/deposit"), ("POST", "/api/demo/transactions/deposit"),
                ("POST", "/transactions/withdrawal"), ("POST", "/api/demo/transactions/withdrawal"),
                ("PATCH", "/transactions/{transaction_id}/tx-hash"),
                ("POST", "/ws/ticket"), ("POST", "/api/demo/ws/ticket"),
            }
            is_user_route = (request.method, path) in user_routes or (
                request.method in {"GET", "PATCH", "DELETE"}
                and (path.startswith("/orders/") or path.startswith("/api/demo/orders/"))
            ) or (
                request.method == "GET"
                and (path.startswith("/instruments/") or path.startswith("/api/demo/instruments/"))
            ) or (
                request.method in {"GET", "POST"}
                and (path.startswith("/tickets/") or path.startswith("/api/demo/tickets/"))
                and (path.endswith("/messages") or path.endswith("/messages/read"))
            ) or (
                request.method == "PATCH"
                and (path.startswith("/transactions/") or path.startswith("/api/demo/transactions/"))
                and path.endswith("/tx-hash")
            ) or (
                request.method in {"PATCH", "POST"}
                and (path.startswith("/positions/") or path.startswith("/api/demo/positions/"))
                and not path.endswith("/close-all")
            )
            if not is_public_route:
                source_ip = resolve_client_ip(request) or "unknown"
                category = "auth" if is_auth_route else ("admin" if is_admin_route else "api")
                limit = min(10, rate_limit_requests) if is_auth_route else (
                    admin_rate_limit_requests if is_admin_route else rate_limit_requests
                )
                now = time.monotonic()
                bucket_key = (source_ip, category)
                with rate_lock:
                    bucket = rate_buckets.setdefault(bucket_key, [])
                    cutoff = now - rate_limit_window_seconds
                    while bucket and bucket[0] <= cutoff:
                        bucket.pop(0)
                    if len(bucket) >= limit:
                        retry_after = max(1, int(rate_limit_window_seconds - (now - bucket[0])))
                        return JSONResponse(
                            status_code=429,
                            content={"detail": "rate_limit_exceeded"},
                            headers={"Retry-After": str(retry_after)},
                        )
                    bucket.append(now)
                    if len(rate_buckets) > 10000:
                        for stale_key in tuple(rate_buckets):
                            values = rate_buckets[stale_key]
                            while values and values[0] <= cutoff:
                                values.pop(0)
                            if not values:
                                rate_buckets.pop(stale_key, None)
            if not route_matches or is_public_route or is_auth_route:
                return await call_next(request)

            authorization = request.headers.get("authorization", "")
            bearer = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
            identity = auth_service.resolve_access(bearer) if auth_service and bearer else None
            if is_identity_route:
                if identity is None:
                    return JSONResponse(status_code=401, content={"detail": "unauthorized"})
                request.state.auth_identity = identity
                return await call_next(request)

            if is_wallet_public_read:
                if identity is not None and identity.get("role") in {"user", "admin"}:
                    request.state.auth_identity = identity
                    return await call_next(request)
                if bearer:
                    return JSONResponse(status_code=401, content={"detail": "unauthorized"})
                key = request.headers.get("X-API-Key") or request.headers.get("X-Demo-Key")
                if key:
                    try:
                        registry.get_engine(key)
                    except (KeyError, RuntimeError):
                        pass
                    else:
                        return await call_next(request)
                return JSONResponse(status_code=401, content={"detail": "unauthorized"})

            if is_admin_route:
                if identity is not None and identity.get("role") == "admin":
                    request.state.auth_identity = identity
                    return await call_next(request)
                if identity is not None:
                    return JSONResponse(status_code=403, content={"detail": "admin_role_required"})
                legacy_bootstrap_allowed = auth_service is None or not auth_service.has_admins()
                supplied_admin_key = request.headers.get("X-Admin-Key", "")
                if legacy_bootstrap_allowed and supplied_admin_key and hmac.compare_digest(supplied_admin_key, admin_key):
                    return await call_next(request)
                audit_admin("admin_authentication", request, outcome="denied")
                return JSONResponse(status_code=401, content={"detail": "unauthorized"})

            if identity is not None and identity.get("role") == "admin":
                if is_user_route:
                    return JSONResponse(status_code=403, content={"detail": "user_role_required"})
                request.state.auth_identity = identity
                return await call_next(request)
            if not is_user_route:
                if identity is not None:
                    return JSONResponse(status_code=403, content={"detail": "user_route_not_allowed"})
                if bearer:
                    return JSONResponse(status_code=401, content={"detail": "unauthorized"})
                key = request.headers.get("X-API-Key") or request.headers.get("X-Demo-Key")
                if key:
                    try:
                        registry.get_engine(key)
                    except (KeyError, RuntimeError):
                        pass
                    else:
                        return JSONResponse(status_code=403, content={"detail": "user_route_not_allowed"})
                return JSONResponse(status_code=401, content={"detail": "unauthorized"})

            if identity is not None:
                if identity["role"] != "user" or not identity["accountId"]:
                    return JSONResponse(status_code=403, content={"detail": "user_role_required"})
                try:
                    current_engine = registry.get_engine_by_id(identity["accountId"])
                except (KeyError, RuntimeError):
                    return JSONResponse(status_code=401, content={"detail": "unauthorized"})
            else:
                if bearer:
                    return JSONResponse(status_code=401, content={"detail": "unauthorized"})
                key = request.headers.get("X-API-Key") or request.headers.get("X-Demo-Key")
                try:
                    current_engine = registry.get_engine(key or "")
                except (KeyError, RuntimeError):
                    return JSONResponse(status_code=401, content={"detail": "unauthorized"})
            request.state.auth_identity = identity
            token = engine.bind_token(current_engine)
            try:
                return await call_next(request)
            finally:
                engine.unbind(token)

    def authenticated(
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
        x_demo_key: str | None = Header(default=None, alias="X-Demo-Key"),
    ):
        supplied_key = x_api_key or x_demo_key
        if registry is not None:
            if engine.current is None:
                raise HTTPException(status_code=401, detail="unauthorized")
        elif not supplied_key or not hmac.compare_digest(supplied_key, api_key):
            raise HTTPException(status_code=401, detail="unauthorized")

    def admin_authenticated(
        request: Request,
        x_admin_key: str | None = Header(default=None, alias="X-Admin-Key"),
    ):
        identity = getattr(request.state, "auth_identity", None)
        if identity is not None and identity.get("role") == "admin":
            return
        # Keep the legacy bootstrap header only until the first admin identity exists.
        # After bootstrap, TRADING_ADMIN_KEY is registration-only.
        legacy_bootstrap_allowed = auth_service is None or not auth_service.has_admins()
        if (registry is None or not legacy_bootstrap_allowed or not x_admin_key
                or not hmac.compare_digest(x_admin_key, admin_key)):
            audit_admin("admin_authentication", request, outcome="denied")
            raise HTTPException(status_code=401, detail="unauthorized")

    def guarded(call):
        try:
            return call()
        except AccountLimitError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="not_found") from exc
        except (ValueError, LookupError, InvalidOperation, TypeError) as exc:
            message = str(exc)
            if isinstance(exc, InvalidOperation) or message.startswith(("invalid_price:", "invalid_stops:", "invalid_volume:", "invalid_request:")):
                status = 400
            elif message.startswith(("market_closed:", "insufficient_margin:", "instrument_not_tradable:", "limit_reached:", "idempotency_key_conflict", "account_not_liquidated:")):
                status = 409
            elif message.startswith(("feed_disconnected:", "feed_subscription_unconfirmed:", "quote_missing:", "stale_quote:", "market_state_unknown:")):
                status = 503
            elif message.startswith("invalid_quote:"):
                status = 502
            else:
                status = 422
            raise HTTPException(status_code=status, detail=message) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    ws_ticket_lock = RLock()
    ws_tickets: dict[str, tuple[str, float]] = {}
    ws_ticket_ttl = 30.0

    def issue_ws_ticket(current_engine):
        raw_ticket = secrets.token_urlsafe(32)
        digest = hashlib.sha256(raw_ticket.encode("utf-8")).hexdigest()
        account_id = current_engine.account.account_id
        now = time.monotonic()
        with ws_ticket_lock:
            expired = [key for key, (_, deadline) in ws_tickets.items() if deadline <= now]
            for key in expired:
                ws_tickets.pop(key, None)
            if len(ws_tickets) >= 4096:
                raise HTTPException(status_code=503, detail="websocket_ticket_capacity")
            ws_tickets[digest] = (account_id, now + ws_ticket_ttl)
        return raw_ticket

    def consume_ws_ticket(raw_ticket: str):
        digest = hashlib.sha256(raw_ticket.encode("utf-8")).hexdigest()
        now = time.monotonic()
        with ws_ticket_lock:
            entry = ws_tickets.pop(digest, None)
        if entry is None:
            return None
        account_id, deadline = entry
        if deadline <= now:
            return None
        if registry is not None:
            try:
                return registry.get_engine_by_id(account_id)
            except KeyError:
                return None
        if engine.account.account_id != account_id or engine._deleted:
            return None
        return engine

    @app.post("/ws/ticket")
    @app.post("/api/demo/ws/ticket")
    def create_ws_ticket(_=Depends(authenticated)):
        current_engine = engine.current if registry is not None else engine
        raw_ticket = issue_ws_ticket(current_engine)
        return JSONResponse(
            content={"ticket": raw_ticket, "expiresInSeconds": int(ws_ticket_ttl)},
            headers={"Cache-Control": "no-store"},
        )

    def quote_snapshot():
        return quote_store.snapshot()

    def order_out(order):
        req = order.request
        return {"id": order.order_id, "symbol": req.instrument.symbol, "side": req.side.value,
                "type": req.order_type.value, "volume": str(req.volume),
                "price": str(req.price) if req.price is not None else None,
                "stopLoss": str(req.stop_loss) if req.stop_loss is not None else None,
                "takeProfit": str(req.take_profit) if req.take_profit is not None else None,
                "status": order.status.value, "createdAt": order.created_at.isoformat(),
                "estimatedCommission": str((req.volume * Decimal("0.40")).quantize(Decimal("0.01"))),
                "comment": req.comment}

    def position_out(item, target_engine=None):
        target_engine = target_engine or engine
        p = item.position
        quote = quote_snapshot().get(p.instrument.symbol)
        current_price = profit = None
        rate = target_engine._rate_for(p.instrument.profit_currency)
        if quote is not None:
            current_price = quote.executable_price(p.side)
            profit = calculate_position_pnl(p, quote, conversion_rate=rate, allow_stale=True)
        margin = calculate_margin(p.instrument, p.volume, p.entry_price, p.leverage, conversion_rate=rate)
        return {"id": item.position_id, "symbol": p.instrument.symbol, "side": p.side.value,
                "volume": str(p.volume), "openPrice": str(p.entry_price), "leverage": p.leverage,
                "currentPrice": str(current_price) if current_price is not None else None,
                "profit": str(profit) if profit is not None else None,
                "quoteStatus": ("last_known" if quote is not None and (quote.stale or quote.market_state == "closed") else "current") if quote is not None else "missing",
                "margin": str(margin),
                "stopLoss": str(item.stop_loss) if item.stop_loss is not None else None,
                "takeProfit": str(item.take_profit) if item.take_profit is not None else None,
                "openTime": item.opened_at.isoformat(), "commissionRemaining": str(item.commission_remaining), "comment": None}

    def trade_out(trade, opened_at=None):
        entry_time = trade.opened_at or opened_at
        return {"id": trade.deal_id, "positionId": trade.position_id,
                "symbol": trade.symbol, "side": trade.side.value,
                "volume": str(trade.volume), "openPrice": str(trade.entry_price),
                "closePrice": str(trade.exit_price), "profit": str(trade.realized_profit),
                "commission": str(trade.commission), "netProfit": str(trade.net_profit),
                "reason": trade.reason,
                "openTime": entry_time.isoformat() if entry_time is not None else None,
                "closeTime": trade.closed_at.isoformat()}

    def account_out(target_engine):
        snapshot = quote_snapshot()
        a = target_engine.account
        positions = target_engine.positions
        unpriced_symbols = sorted({
            item.position.instrument.symbol for item in positions
            if snapshot.get(item.position.instrument.symbol) is None
        })
        last_known_symbols = sorted({
            item.position.instrument.symbol for item in positions
            if (current := snapshot.get(item.position.instrument.symbol)) is not None
            and (current.stale or current.market_state == "closed")
        })
        if unpriced_symbols:
            return {
                "id": a.account_id, "name": a.settings.name, "currency": a.currency,
                "status": a.status.value,
                "balance": str(a.balance), "equity": None, "margin": None,
                "freeMargin": None, "marginLevel": None, "floatingProfit": None,
                "valuationStatus": "missing_quotes",
                "unpricedSymbols": unpriced_symbols,
                "lastKnownSymbols": last_known_symbols,
                "leverage": a.settings.leverage,
                "stopOutLevel": str(a.settings.stop_out_level),
                "marginCallLevel": str(a.settings.margin_call_level),
                "openPositions": len(positions),
                "pendingOrders": len(target_engine.pending_orders),
                "createdAt": a.created_at,
            }

        metrics = guarded(lambda: target_engine.snapshot(snapshot))
        return {
            "id": a.account_id, "name": a.settings.name, "currency": a.currency,
            "status": a.status.value,
            "balance": str(metrics.balance), "equity": str(metrics.equity),
            "margin": str(metrics.margin), "freeMargin": str(metrics.free_margin),
            "marginLevel": str(metrics.margin_level) if metrics.margin_level is not None else None,
            "floatingProfit": str(metrics.floating_profit),
            "valuationStatus": "last_known_prices" if last_known_symbols else "current",
            "unpricedSymbols": [], "lastKnownSymbols": last_known_symbols,
            "leverage": a.settings.leverage,
            "stopOutLevel": str(a.settings.stop_out_level),
            "marginCallLevel": str(a.settings.margin_call_level),
            "openPositions": len(positions),
            "pendingOrders": len(target_engine.pending_orders),
            "createdAt": a.created_at,
        }

    @app.post("/auth/register", status_code=201)
    def register_user(body: AuthRegisterBody, request: Request):
        if registry is None or auth_service is None:
            raise HTTPException(status_code=404, detail="not_found")
        created = guarded(lambda: registry.create_account(
            name=body.full_name, client_ip=resolve_client_ip(request),
        ))
        try:
            session = auth_service.register_user(body.email, body.full_name, body.password, created.account_id)
        except AuthError as exc:
            registry.revoke_account(created.account_id)
            status = 409 if str(exc) == "email_already_registered" else 400
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        audit_admin("user_registered", request, account_id=created.account_id)
        return session

    @app.post("/auth/admin/register", status_code=201)
    def register_admin(body: AdminRegisterBody, request: Request):
        if auth_service is None:
            raise HTTPException(status_code=404, detail="not_found")
        try:
            session = auth_service.register_admin(body.email, body.full_name, body.password, body.admin_key)
        except AuthError as exc:
            status = 409 if str(exc) == "email_already_registered" else 400
            if str(exc) == "invalid_admin_registration_key":
                status = 401
            audit_admin("admin_registration", request, outcome="denied")
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        audit_admin("admin_registered", request)
        return session

    @app.post("/auth/login")
    def login(body: AuthLoginBody):
        if auth_service is None:
            raise HTTPException(status_code=404, detail="not_found")
        try:
            return auth_service.login(body.email, body.password)
        except AuthError as exc:
            raise HTTPException(status_code=401, detail="invalid_email_or_password") from exc

    @app.post("/auth/refresh")
    def refresh_session(body: AuthRefreshBody):
        if auth_service is None:
            raise HTTPException(status_code=404, detail="not_found")
        try:
            return auth_service.refresh(body.refresh_token)
        except AuthError as exc:
            raise HTTPException(status_code=401, detail="invalid_or_expired_refresh_token") from exc

    @app.post("/auth/logout")
    def logout_session(body: AuthLogoutBody):
        if auth_service is not None:
            auth_service.logout(body.refresh_token)
        return Response(status_code=204)

    @app.post("/auth/rate-limit")
    def check_auth_rate_limit(body: AuthRateLimitBody):
        if auth_service is None:
            raise HTTPException(status_code=404, detail="not_found")
        try:
            allowed = auth_service.check_and_increment_rate_limit(
                body.p_identifier, body.p_type, body.p_max_attempts, body.p_window_minutes,
            )
        except AuthError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"allowed": allowed}

    @app.get("/auth/me")
    def current_identity(request: Request):
        identity = getattr(request.state, "auth_identity", None)
        if identity is None:
            authorization = request.headers.get("authorization", "")
            bearer = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
            identity = auth_service.resolve_access(bearer) if auth_service and bearer else None
        if identity is None:
            raise HTTPException(status_code=401, detail="unauthorized")
        return {"user": identity}


    def profile_payload(request: Request):
        identity = getattr(request.state, "auth_identity", None) or {}
        if identity.get("role") != "user":
            raise HTTPException(status_code=403, detail="user_role_required")
        target = engine.current
        summary = account_out(target)
        return {
            "id": identity["id"],
            "email": identity["email"],
            "full_name": identity["fullName"],
            "balance": summary["balance"],
            "role": identity["role"],
            "created_at": identity.get("createdAt") or summary.get("createdAt"),
            "liquidated": str(summary.get("status", "")).lower() == "liquidated",
            "equity": summary.get("equity"),
            "used_margin": summary.get("margin"),
            "free_margin": summary.get("freeMargin"),
            "margin_level": summary.get("marginLevel"),
        }

    @app.get("/profile", dependencies=[Depends(authenticated)])
    def get_user_profile(request: Request):
        return profile_payload(request)

    @app.patch("/profile", dependencies=[Depends(authenticated)])
    def update_user_profile(body: ProfileUpdateBody, request: Request):
        identity = getattr(request.state, "auth_identity", None) or {}
        if identity.get("role") != "user":
            raise HTTPException(status_code=403, detail="user_role_required")
        try:
            auth_service.update_profile(identity["id"], body.full_name)
        except AuthError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        updated = dict(identity)
        updated["fullName"] = " ".join(body.full_name.split())
        request.state.auth_identity = updated
        return profile_payload(request)


    def _validate_wallet_payload(payload: dict, *, partial: bool = False) -> None:
        required = ("name", "currency", "network", "wallet_address")
        if partial:
            missing = [
                key for key in required
                if key in payload and not str(payload[key] or "").strip()
            ]
        else:
            missing = [
                key for key in required
                if not str(payload.get(key, "")).strip()
            ]
        if missing:
            raise HTTPException(
                status_code=422,
                detail={"wallet_fields_required": missing},
            )
        for key, maximum in (
            ("name", 120), ("currency", 12), ("network", 80),
            ("wallet_address", 512),
        ):
            if key in payload and payload[key] is not None:
                if len(str(payload[key]).strip()) > maximum:
                    raise HTTPException(status_code=422, detail=f"{key}_too_long")
        image_url = payload.get("image_url")
        if image_url and not str(image_url).startswith(("https://", "http://")):
            raise HTTPException(status_code=422, detail="invalid_image_url")
        if image_url and len(str(image_url)) > 2048:
            raise HTTPException(status_code=422, detail="image_url_too_long")
        if "display_order" in payload:
            if not -1000000 <= int(payload["display_order"]) <= 1000000:
                raise HTTPException(status_code=422, detail="invalid_display_order")

    @app.get("/api/demo/wallets")
    @app.get("/wallets")
    def list_wallets(request: Request):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        identity = getattr(request.state, "auth_identity", None)
        # Customers see active destinations only. Admins can also inspect
        # inactive destinations so they can reactivate or remove them.
        items = registry.store.list_wallets(
            active_only=not (identity is not None and identity.get("role") == "admin")
        )
        return {"count": len(items), "wallets": list(items)}

    @app.post("/api/demo/wallets", status_code=201, dependencies=[Depends(admin_authenticated)])
    @app.post("/wallets", status_code=201, dependencies=[Depends(admin_authenticated)])
    def create_wallet(body: WalletCreateBody, request: Request):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        payload = body.model_dump()
        _validate_wallet_payload(payload)
        item = registry.store.create_wallet(payload)
        audit_admin("wallet_created", request, details={
            "walletId": item["id"],
            "currency": item["currency"],
            "network": item["network"],
        })
        return item

    @app.patch("/api/demo/wallets/{wallet_id}", dependencies=[Depends(admin_authenticated)])
    @app.patch("/wallets/{wallet_id}", dependencies=[Depends(admin_authenticated)])
    def update_wallet(wallet_id: str, body: WalletUpdateBody, request: Request):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        payload = body.model_dump(exclude_unset=True)
        _validate_wallet_payload(payload, partial=True)
        try:
            item = registry.store.update_wallet(wallet_id, payload)
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if item is None:
            raise HTTPException(status_code=404, detail="wallet_not_found")
        audit_admin("wallet_updated", request, details={
            "walletId": wallet_id,
            "fields": sorted(payload),
        })
        return item

    @app.delete(
        "/api/demo/wallets/{wallet_id}",
        status_code=204,
        dependencies=[Depends(admin_authenticated)],
    )
    @app.delete(
        "/wallets/{wallet_id}",
        status_code=204,
        dependencies=[Depends(admin_authenticated)],
    )
    def delete_wallet(wallet_id: str, request: Request):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        if not registry.store.delete_wallet(wallet_id):
            raise HTTPException(status_code=404, detail="wallet_not_found")
        audit_admin("wallet_deleted", request, details={"walletId": wallet_id})
        return Response(status_code=204)

    def transaction_out(item: dict) -> dict:
        return {
            "id": item["id"], "accountId": item["account_id"],
            "userId": item["user_id"], "userName": item["user_name"],
            "userEmail": item["user_email"], "type": item["type"],
            "status": item["status"], "amount": item["amount"],
            "walletId": item["wallet_id"], "walletName": item["wallet_name"],
            "walletCurrency": item["wallet_currency"], "walletNetwork": item["wallet_network"],
            "walletAddress": item["wallet_address"],
            "destinationAddress": item["destination_address"],
            "txHash": item["tx_hash"], "createdAt": item["created_at"],
            "updatedAt": item["updated_at"], "completedAt": item["completed_at"],
            "rejectedAt": item["rejected_at"],
        }

    def transaction_amount(raw) -> Decimal:
        amount = guarded(lambda: decimal_value(raw, field="amount"))
        if not amount.is_finite() or amount <= 0 or amount > registry.max_balance:
            raise HTTPException(status_code=400, detail="invalid_transaction_amount")
        return amount

    def ensure_no_open_positions(target_engine, *, include_pending: bool = False):
        with target_engine._lock:
            if target_engine.positions:
                raise HTTPException(status_code=409, detail="open_positions_must_be_closed")
            if include_pending and target_engine.pending_orders:
                raise HTTPException(status_code=409, detail="pending_orders_must_be_cancelled")

    @app.get("/api/demo/transactions", dependencies=[Depends(authenticated)])
    @app.get("/transactions", dependencies=[Depends(authenticated)])
    def list_user_transactions(request: Request, type: Literal["deposit", "withdrawal"] | None = None,
                               limit: int = 100):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        if not 1 <= limit <= 500:
            raise HTTPException(status_code=422, detail="limit_must_be_between_1_and_500")
        identity = getattr(request.state, "auth_identity", None) or {}
        account_id = engine.current.account.account_id if registry is not None else None
        items = registry.store.list_transactions(
            account_id=account_id, transaction_type=type, limit=limit,
        )
        return {"count": len(items), "transactions": [transaction_out(item) for item in items]}

    @app.post("/api/demo/transactions/deposit", status_code=201, dependencies=[Depends(authenticated)])
    @app.post("/transactions/deposit", status_code=201, dependencies=[Depends(authenticated)])
    def create_deposit_transaction(body: DepositTransactionBody, request: Request):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        identity = getattr(request.state, "auth_identity", None) or {}
        if identity.get("role") != "user" or not identity.get("accountId"):
            raise HTTPException(status_code=403, detail="user_role_required")
        amount = transaction_amount(body.amount)
        wallet = next((w for w in registry.store.list_wallets(active_only=True)
                       if w["id"] == body.wallet_id), None)
        if wallet is None:
            raise HTTPException(status_code=404, detail="active_wallet_not_found")
        target = engine.current
        record = {
            "account_id": target.account.account_id, "user_id": identity["id"],
            "user_name": identity["fullName"], "user_email": identity["email"],
            "type": "deposit", "amount": str(amount), "wallet_id": wallet["id"],
            "wallet_name": wallet["name"], "wallet_currency": wallet["currency"],
            "wallet_network": wallet["network"], "wallet_address": wallet["wallet_address"],
        }
        item = registry.store.create_transaction(record)
        return transaction_out(item)

    @app.post("/api/demo/transactions/withdrawal", status_code=201, dependencies=[Depends(authenticated)])
    @app.post("/transactions/withdrawal", status_code=201, dependencies=[Depends(authenticated)])
    def create_withdrawal_transaction(body: WithdrawalTransactionBody, request: Request):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        identity = getattr(request.state, "auth_identity", None) or {}
        if identity.get("role") != "user" or not identity.get("accountId"):
            raise HTTPException(status_code=403, detail="user_role_required")
        destination = body.destination_address.strip()
        if not destination or len(destination) > 512:
            raise HTTPException(status_code=422, detail="invalid_destination_address")
        amount = transaction_amount(body.amount)
        wallet = next((w for w in registry.store.list_wallets(active_only=True)
                       if w["id"] == body.wallet_id), None)
        if wallet is None:
            raise HTTPException(status_code=404, detail="active_wallet_not_found")
        target = engine.current
        with target._lock:
            # Withdrawals are only allowed when the trading account is flat:
            # both open positions and unfilled pending orders must be cleared.
            ensure_no_open_positions(target, include_pending=True)
            if amount > target.account.balance:
                raise HTTPException(status_code=409, detail="insufficient_balance")
            target.adjust_balance(amount, "debit", event_type="withdrawal_reserved")
            try:
                item = registry.store.create_transaction({
                    "account_id": target.account.account_id, "user_id": identity["id"],
                    "user_name": identity["fullName"], "user_email": identity["email"],
                    "type": "withdrawal", "amount": str(amount), "wallet_id": wallet["id"],
                    "wallet_name": wallet["name"], "wallet_currency": wallet["currency"],
                    "wallet_network": wallet["network"], "wallet_address": wallet["wallet_address"],
                    "destination_address": destination,
                })
            except Exception:
                target.adjust_balance(amount, "credit", event_type="withdrawal_reservation_rolled_back")
                raise
        return transaction_out(item)

    @app.patch("/api/demo/transactions/{transaction_id}/tx-hash", dependencies=[Depends(authenticated)])
    @app.patch("/transactions/{transaction_id}/tx-hash", dependencies=[Depends(authenticated)])
    def update_deposit_hash(transaction_id: str, body: DepositHashBody, request: Request):
        identity = getattr(request.state, "auth_identity", None) or {}
        if identity.get("role") != "user" or not identity.get("accountId"):
            raise HTTPException(status_code=403, detail="user_role_required")
        tx_hash = body.tx_hash.strip()
        if not tx_hash or len(tx_hash) > 256:
            raise HTTPException(status_code=422, detail="invalid_transaction_hash")
        item = registry.store.update_transaction_hash(
            transaction_id, identity["accountId"], tx_hash,
        )
        if item is None:
            raise HTTPException(status_code=409, detail="deposit_hash_not_editable")
        return transaction_out(item)

    def ticket_out(item: dict) -> dict:
        return {'id':item['id'],'userId':item['user_id'],'userEmail':item['user_email'],'subject':item['subject'],'category':item['category'],'status':item['status'],'priority':item['priority'],'createdAt':item['created_at'],'updatedAt':item['updated_at'],'closedAt':item['closed_at'],'closedBy':item['closed_by']}

    def ticket_message_out(item: dict) -> dict:
        return {'id':item['id'],'ticketId':item['ticket_id'],'senderId':item['sender_id'],'senderRole':item['sender_role'],'message':item['message'],'createdAt':item['created_at'],'readAt':item['read_at']}

    @app.get('/tickets', dependencies=[Depends(authenticated)])
    @app.get('/api/demo/tickets', dependencies=[Depends(authenticated)])
    def list_tickets(request: Request, status: Literal['open','in_progress','closed'] | None = None, limit: int = 200):
        if registry is None: raise HTTPException(status_code=404, detail='not_found')
        if not 1 <= limit <= 500: raise HTTPException(status_code=422, detail='invalid_ticket_limit')
        identity = getattr(request.state, 'auth_identity', None) or {}
        is_admin = identity.get('role') == 'admin'
        items = registry.store.list_tickets(user_id=None if is_admin else identity.get('id'), status=status, limit=limit)
        return {'count':len(items),'tickets':[ticket_out(item) for item in items]}

    @app.post('/tickets', status_code=201, dependencies=[Depends(authenticated)])
    @app.post('/api/demo/tickets', status_code=201, dependencies=[Depends(authenticated)])
    def create_ticket(body: CreateTicketBody, request: Request):
        identity = getattr(request.state, 'auth_identity', None) or {}
        if identity.get('role') != 'user': raise HTTPException(status_code=403, detail='user_role_required')
        subject, message = body.subject.strip(), body.message.strip()
        if not 1 <= len(subject) <= 120: raise HTTPException(status_code=422, detail='subject_must_be_1_to_120_characters')
        if not 1 <= len(message) <= 10000: raise HTTPException(status_code=422, detail='message_must_be_1_to_10000_characters')
        item = registry.store.create_ticket(user_id=identity['id'], user_email=identity['email'], subject=subject, category=body.category, message=message)
        return ticket_out(item)

    @app.get('/ticket-messages', dependencies=[Depends(authenticated)])
    @app.get('/api/demo/ticket-messages', dependencies=[Depends(authenticated)])
    def list_user_ticket_messages(request: Request, limit: int = 5000):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        if not 1 <= limit <= 10000:
            raise HTTPException(status_code=422, detail="invalid_ticket_message_limit")
        identity = getattr(request.state, "auth_identity", None) or {}
        if identity.get("role") != "user":
            raise HTTPException(status_code=403, detail="user_role_required")
        items = registry.store.list_ticket_messages_for_user(identity["id"], limit=limit)
        return {"count": len(items), "messages": [ticket_message_out(item) for item in items]}

    @app.get('/tickets/{ticket_id}/messages', dependencies=[Depends(authenticated)])
    @app.get('/api/demo/tickets/{ticket_id}/messages', dependencies=[Depends(authenticated)])
    def get_ticket_messages(ticket_id: str, request: Request):
        identity = getattr(request.state, 'auth_identity', None) or {}
        ticket = registry.store.get_ticket(ticket_id)
        if ticket is None: raise HTTPException(status_code=404, detail='ticket_not_found')
        is_admin = identity.get('role') == 'admin'
        if not is_admin and ticket['user_id'] != identity.get('id'): raise HTTPException(status_code=404, detail='ticket_not_found')
        messages = registry.store.list_ticket_messages(ticket_id, mark_user_read_by=identity['id'] if is_admin else None)
        return {'ticket':ticket_out(ticket),'messages':[ticket_message_out(item) for item in messages]}

    @app.post('/tickets/{ticket_id}/messages/read', dependencies=[Depends(authenticated)])
    @app.post('/api/demo/tickets/{ticket_id}/messages/read', dependencies=[Depends(authenticated)])
    def mark_user_ticket_messages_read(ticket_id: str, request: Request):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        identity = getattr(request.state, "auth_identity", None) or {}
        if identity.get("role") != "user":
            raise HTTPException(status_code=403, detail="user_role_required")
        ticket = registry.store.get_ticket(ticket_id)
        if ticket is None or ticket["user_id"] != identity.get("id"):
            raise HTTPException(status_code=404, detail="ticket_not_found")
        marked = registry.store.mark_ticket_messages_read(ticket_id, sender_role="user")
        return {"ticketId": ticket_id, "markedCount": marked}

    @app.post('/tickets/{ticket_id}/messages', status_code=201, dependencies=[Depends(authenticated)])
    @app.post('/api/demo/tickets/{ticket_id}/messages', status_code=201, dependencies=[Depends(authenticated)])
    def reply_ticket(ticket_id: str, body: TicketMessageBody, request: Request):
        identity = getattr(request.state, 'auth_identity', None) or {}
        ticket = registry.store.get_ticket(ticket_id)
        if ticket is None: raise HTTPException(status_code=404, detail='ticket_not_found')
        if identity.get('role') != 'admin' and ticket['user_id'] != identity.get('id'): raise HTTPException(status_code=404, detail='ticket_not_found')
        message = body.message.strip()
        if not 1 <= len(message) <= 10000: raise HTTPException(status_code=422, detail='message_must_be_1_to_10000_characters')
        item = registry.store.create_ticket_message(ticket_id, sender_id=identity['id'], sender_role=identity['role'], message=message)
        if item is None: raise HTTPException(status_code=409, detail='ticket_closed')
        return ticket_message_out(item)

    @app.get('/admin/tickets', dependencies=[Depends(admin_authenticated)])
    @app.get('/api/demo/admin/tickets', dependencies=[Depends(admin_authenticated)])
    def list_admin_tickets(status: Literal['open','in_progress','closed'] | None = None, limit: int = 200):
        if not 1 <= limit <= 500: raise HTTPException(status_code=422, detail='invalid_ticket_limit')
        items = registry.store.list_tickets(status=status, limit=limit)
        return {'count':len(items),'tickets':[ticket_out(item) for item in items]}

    @app.get('/admin/tickets/{ticket_id}/messages', dependencies=[Depends(admin_authenticated)])
    @app.get('/api/demo/admin/tickets/{ticket_id}/messages', dependencies=[Depends(admin_authenticated)])
    def get_admin_ticket_messages(ticket_id: str, request: Request):
        ticket = registry.store.get_ticket(ticket_id)
        if ticket is None: raise HTTPException(status_code=404, detail='ticket_not_found')
        identity = getattr(request.state, 'auth_identity', None) or {}
        messages = registry.store.list_ticket_messages(ticket_id, mark_user_read_by=identity.get('id'))
        return {'ticket':ticket_out(ticket),'messages':[ticket_message_out(item) for item in messages]}

    @app.post('/admin/tickets/{ticket_id}/messages', status_code=201, dependencies=[Depends(admin_authenticated)])
    @app.post('/api/demo/admin/tickets/{ticket_id}/messages', status_code=201, dependencies=[Depends(admin_authenticated)])
    def admin_reply_ticket(ticket_id: str, body: TicketMessageBody, request: Request):
        identity = getattr(request.state, 'auth_identity', None) or {}
        message = body.message.strip()
        if not 1 <= len(message) <= 10000: raise HTTPException(status_code=422, detail='message_must_be_1_to_10000_characters')
        item = registry.store.create_ticket_message(ticket_id, sender_id=identity['id'], sender_role='admin', message=message)
        if item is None: raise HTTPException(status_code=409, detail='ticket_closed_or_not_found')
        return ticket_message_out(item)
    @app.patch('/admin/tickets/{ticket_id}', dependencies=[Depends(admin_authenticated)])
    @app.patch('/api/demo/admin/tickets/{ticket_id}', dependencies=[Depends(admin_authenticated)])
    def set_ticket_status(ticket_id: str, body: TicketStatusBody, request: Request):
        identity = getattr(request.state, 'auth_identity', None) or {}
        item = registry.store.update_ticket_status(ticket_id, status=body.status, admin_id=identity.get('id',''))
        if item is None: raise HTTPException(status_code=409, detail='ticket_not_found_or_closed')
        audit_admin('ticket_status_changed', request, details={'ticketId':ticket_id,'status':body.status})
        return ticket_out(item)
    @app.get("/api/demo/admin/transactions", dependencies=[Depends(admin_authenticated)])
    @app.get("/admin/transactions", dependencies=[Depends(admin_authenticated)])
    def list_admin_transactions(type: Literal["deposit", "withdrawal"] | None = None,
                                status: Literal["pending", "processing", "completed", "rejected"] | None = None,
                                account_id: str | None = None,
                                limit: int = 500):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        if not 1 <= limit <= 1000:
            raise HTTPException(status_code=422, detail="limit_must_be_between_1_and_1000")
        items = registry.store.list_transactions(
            account_id=account_id, transaction_type=type, status=status, limit=limit,
        )
        return {"count": len(items), "transactions": [transaction_out(item) for item in items]}

    @app.patch("/api/demo/admin/transactions/{transaction_id}", dependencies=[Depends(admin_authenticated)])
    @app.patch("/admin/transactions/{transaction_id}", dependencies=[Depends(admin_authenticated)])
    def update_admin_transaction(transaction_id: str, body: AdminTransactionStatusBody, request: Request):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        item = registry.store.get_transaction(transaction_id)
        if item is None:
            raise HTTPException(status_code=404, detail="transaction_not_found")
        target = guarded(lambda: registry.get_engine_by_id(item["account_id"]))
        with target._lock:
            event_type = (
                "deposit_completed" if body.status == "completed" and item["type"] == "deposit"
                else "withdrawal_refunded" if body.status == "rejected" and item["type"] == "withdrawal"
                else None
            )

            def funding_event_exists() -> bool:
                return event_type is not None and any(
                    event.event_type == event_type
                    and event.payload.get("transaction_id") == transaction_id
                    for event in target.events
                )

            terminal = item["status"] in {"completed", "rejected"}
            if terminal:
                if item["status"] != body.status:
                    raise HTTPException(status_code=409, detail="transaction_already_finalized")
                if event_type is None or funding_event_exists():
                    return transaction_out(item)
            else:
                if body.status == "completed":
                    ensure_no_open_positions(
                        target,
                        include_pending=item["type"] == "withdrawal",
                    )
                if body.status == "rejected" and item["type"] == "withdrawal":
                    ensure_no_open_positions(target, include_pending=True)
                changed = registry.store.transition_transaction(transaction_id, body.status)
                if changed is None:
                    raise HTTPException(status_code=409, detail="transaction_already_finalized")

            # A terminal status may have been committed immediately before a
            # process restart interrupted its balance event. Replaying the same
            # status repairs that gap without applying the balance twice.
            if event_type is not None and not funding_event_exists():
                try:
                    registry.adjust_balance(
                        item["account_id"], item["amount"], "credit",
                        event_type=event_type, event_details={"transaction_id": transaction_id},
                    )
                except Exception:
                    # Roll back a newly claimed status only when the corresponding
                    # balance event definitely did not commit.
                    if not terminal and not funding_event_exists():
                        registry.store.restore_transaction_status(transaction_id, item["status"])
                    raise
        audit_admin("transaction_status_updated", request, account_id=item["account_id"],
                    details={"transactionId": transaction_id, "type": item["type"], "status": body.status})
        return transaction_out(registry.store.get_transaction(transaction_id))

    @app.get("/api/demo/accounts", dependencies=[Depends(admin_authenticated)])
    @app.get("/accounts", dependencies=[Depends(admin_authenticated)])
    def list_admin_accounts():
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        accounts = []
        for record in registry.admin_accounts():
            target = record["engine"]
            summary = account_out(target)
            accounts.append({
                **summary,
                "credential": {
                    "status": record["credential_status"],
                    "createdAt": record["created_at"],
                    "lastUsedAt": record["last_used_at"],
                },
                "positions": [position_out(item, target) for item in target.positions],
                "orders": [order_out(item) for item in target.pending_orders],
                "history": [trade_out(item) for item in reversed(target.history)],
                "events": [{
                    "sequence": event.sequence,
                    "type": event.event_type,
                    "occurredAt": event.occurred_at.isoformat(),
                    "aggregateId": event.aggregate_id,
                    "payload": dict(event.payload),
                } for event in target.events[-50:]],
            })
        return {"count": len(accounts), "accounts": accounts}

    @app.get("/api/demo/accounts/{account_id}/balance-history", dependencies=[Depends(admin_authenticated)])
    @app.get("/accounts/{account_id}/balance-history", dependencies=[Depends(admin_authenticated)])
    def account_balance_history(account_id: str):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        target = guarded(lambda: registry.get_engine_by_id(account_id))
        records = []
        stored_initial = registry.store.initial_balance(account_id)
        initial_balance = Decimal(stored_initial) if stored_initial is not None else None
        deposits = Decimal("0")
        withdrawals = Decimal("0")
        commissions = Decimal("0")
        realized_profit = Decimal("0")
        liquidation_deficit = Decimal("0")
        running_balance = initial_balance

        for event in target.events:
            payload = dict(event.payload)
            kind = event.event_type
            before = running_balance
            amount = None
            label = kind.replace("_", " ").title()
            direction = "neutral"
            details = None

            if kind == "account_reset":
                initial_balance = Decimal(str(payload.get("balance", "0")))
                deposits = withdrawals = commissions = realized_profit = Decimal("0")
                liquidation_deficit = Decimal("0")
                before = running_balance
                running_balance = initial_balance
                amount = initial_balance
                label = "Account reset / opening balance"
                direction = "positive" if amount >= 0 else "negative"
            elif kind in {"balance_adjusted", "deposit_completed", "withdrawal_reserved", "withdrawal_refunded"}:
                amount = Decimal(str(payload.get("amount", "0")))
                operation = payload.get("operation")
                if kind == "deposit_completed" or (kind == "balance_adjusted" and operation == "credit"):
                    deposits += amount
                    running_balance = (running_balance + amount) if running_balance is not None else None
                    label, direction = "Deposit completed", "positive"
                elif kind == "withdrawal_reserved" or (kind == "balance_adjusted" and operation == "debit"):
                    withdrawals += amount
                    running_balance = (running_balance - amount) if running_balance is not None else None
                    label, direction = "Withdrawal reserved", "negative"
                elif kind == "withdrawal_refunded":
                    withdrawals -= amount
                    running_balance = (running_balance + amount) if running_balance is not None else None
                    label, direction = "Rejected withdrawal refunded", "positive"
            elif kind == "position_opened":
                amount = Decimal(str(payload.get("commission", "0")))
                commissions += amount
                running_balance = (running_balance - amount) if running_balance is not None else None
                label, direction = "Entry commission", "negative"
                details = payload.get("symbol")
            elif kind == "position_closed":
                # The opening commission was already deducted by position_opened.
                # A close event changes balance by gross realized P/L only; expose
                # net P/L separately so the UI cannot accidentally deduct it twice.
                amount = Decimal(str(payload.get("profit", "0")))
                close_commission = Decimal(str(payload.get("commission", "0")))
                net_profit = Decimal(str(payload.get("net_profit", amount - close_commission)))
                realized_profit += amount
                running_balance = (running_balance + amount) if running_balance is not None else None
                label = "Trade closed · " + str(payload.get("symbol") or "Position")
                direction = "positive" if amount >= 0 else "negative"
                details = f"{payload.get('reason') or 'closed'} · net P/L {net_profit} · allocated commission {close_commission}"
            elif kind == "account_liquidated":
                # Liquidation closes positions with emit_event=False. Their gross
                # realized P/L is therefore recorded here exactly once.
                closed_deals = payload.get("closed_deals") or []
                amount = sum(
                    (Decimal(str(deal.get("realized_profit", "0"))) for deal in closed_deals),
                    Decimal("0"),
                )
                realized_profit += amount
                direction = "positive" if amount >= 0 else "negative"
                label = "Account liquidated"
                details = f"{len(closed_deals)} position(s) closed · stop-out"
                if payload.get("balance") is not None:
                    running_balance = Decimal(str(payload["balance"]))
            elif kind == "negative_balance_reset":
                loss = Decimal(str(payload.get("loss", "0")))
                liquidation_deficit += abs(loss)
                amount = abs(loss)
                label, direction = "Negative balance absorbed", "negative"
                details = "Deficit reset after liquidation; not a withdrawal"
                running_balance = Decimal("0")
            elif kind == "account_reactivated":
                label = "Account reactivated"
                details = "Trading access restored; balance unchanged"

            # Event snapshots are authoritative when present. Do not let unrelated
            # events overwrite the tracked balance.
            if payload.get("balance") is not None and kind not in {"account_liquidated"}:
                running_balance = Decimal(str(payload["balance"]))

            records.append({
                "sequence": event.sequence,
                "type": kind,
                "label": label,
                "direction": direction,
                "occurredAt": event.occurred_at.isoformat(),
                "aggregateId": event.aggregate_id,
                "amount": str(amount) if amount is not None else None,
                "netProfit": (
                    str(Decimal(str(payload.get("net_profit", payload.get("profit", "0")))))
                    if kind == "position_closed" else None
                ),
                "commission": (
                    str(Decimal(str(payload.get("commission", "0"))))
                    if kind in {"position_opened", "position_closed"} else None
                ),
                "details": details,
                "balanceBefore": str(before) if before is not None else None,
                "balanceAfter": str(running_balance) if running_balance is not None else None,
                "balance": str(running_balance) if running_balance is not None else None,
                "payload": payload,
            })
        return {
            "accountId": account_id,
            "currency": target.account.currency,
            "initialBalance": str(initial_balance) if initial_balance is not None else None,
            "deposits": str(deposits),
            "withdrawals": str(withdrawals),
            "commissions": str(commissions),
            "realizedProfit": str(realized_profit),
            "liquidationDeficit": str(liquidation_deficit),
            "currentBalance": str(target.account.balance),
            "records": list(reversed(records)),
            "initialBalanceAvailable": initial_balance is not None,
        }

    @app.get("/api/demo/admin/audit", dependencies=[Depends(admin_authenticated)])
    @app.get("/admin/audit", dependencies=[Depends(admin_authenticated)])
    def list_admin_audit(limit: int = 100):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        try:
            records = registry.store.load_admin_audit(limit)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"count": len(records), "events": list(records)}

    @app.post("/api/demo/accounts", status_code=201, dependencies=[Depends(admin_authenticated)])
    @app.post("/accounts", status_code=201, dependencies=[Depends(admin_authenticated)])
    def create_account(body: CreateAccountBody, request: Request):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        created = guarded(lambda: registry.create_account(
            balance=body.balance, leverage=body.leverage, stop_out_level=body.stop_out_level,
            margin_call_level=body.margin_call_level, name=body.name, currency=body.currency,
            client_ip=resolve_client_ip(request),
        ))
        audit_admin("account_created", request, account_id=created.account_id, details={
            "balance": str(created.balance), "leverage": body.leverage,
            "currency": body.currency,
        })
        created_engine = registry.get_engine(created.account_key)
        return {"accountId": created.account_id, "accountKey": created.account_key,
                "note": "Send this key in X-API-Key. It is shown once and cannot be recovered.",
                "account": account_out(created_engine)}

    @app.post("/api/demo/accounts/{account_id}/balance", dependencies=[Depends(admin_authenticated)])
    @app.post("/accounts/{account_id}/balance", dependencies=[Depends(admin_authenticated)])
    def adjust_account_balance(account_id: str, body: BalanceAdjustmentBody, request: Request):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        target_engine = guarded(lambda: registry.adjust_balance(
            account_id, body.amount, body.operation
        ))
        audit_admin("balance_adjusted", request, account_id=account_id, details={
            "operation": body.operation, "amount": str(body.amount),
        })
        return account_out(target_engine)

    @app.patch("/api/demo/accounts/{account_id}/settings", dependencies=[Depends(admin_authenticated)])
    @app.patch("/accounts/{account_id}/settings", dependencies=[Depends(admin_authenticated)])
    def update_admin_account_settings(account_id: str, body: UpdateAccountBody, request: Request):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        target_engine = guarded(lambda: registry.get_engine_by_id(account_id))
        current = target_engine.account.settings
        settings = guarded(lambda: AccountSettings(
            current.leverage if body.leverage is None else body.leverage,
            current.stop_out_level if body.stop_out_level is None else decimal_value(body.stop_out_level, field="stop_out_level"),
            current.margin_call_level if body.margin_call_level is None else decimal_value(body.margin_call_level, field="margin_call_level"),
            body.name if "name" in body.model_fields_set else current.name,
        ))
        guarded(lambda: target_engine.update_settings(settings, quote_snapshot()))
        audit_admin("account_settings_updated", request, account_id=account_id, details={
            "leverage": settings.leverage,
            "stopOutLevel": str(settings.stop_out_level),
            "marginCallLevel": str(settings.margin_call_level),
            "nameChanged": "name" in body.model_fields_set,
        })
        return account_out(target_engine)

    @app.post("/api/demo/accounts/{account_id}/reactivate", dependencies=[Depends(admin_authenticated)])
    @app.post("/accounts/{account_id}/reactivate", dependencies=[Depends(admin_authenticated)])
    def reactivate_account(account_id: str, request: Request):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        target_engine = guarded(lambda: registry.reactivate_account(account_id))
        audit_admin("account_reactivated", request, account_id=account_id)
        return account_out(target_engine)

    @app.post("/api/demo/accounts/{account_id}/rotate-key", dependencies=[Depends(admin_authenticated)])
    @app.post("/accounts/{account_id}/rotate-key", dependencies=[Depends(admin_authenticated)])
    def rotate_account_key(account_id: str, request: Request):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        new_key = guarded(lambda: registry.rotate_account_key(account_id))
        audit_admin("account_key_rotated", request, account_id=account_id)
        return {"accountId": account_id, "accountKey": new_key}

    @app.delete("/api/demo/accounts/{account_id}", status_code=204, dependencies=[Depends(admin_authenticated)])
    @app.delete("/accounts/{account_id}", status_code=204, dependencies=[Depends(admin_authenticated)])
    def revoke_account(account_id: str, request: Request):
        if registry is None:
            raise HTTPException(status_code=404, detail="not_found")
        guarded(lambda: registry.revoke_account(account_id))
        if auth_service is not None:
            auth_service.disable_account(account_id)
        audit_admin("account_revoked", request, account_id=account_id)
        return Response(status_code=204)

    @app.get("/api/demo/health")
    @app.get("/health")
    def health():
        return {"status": "ok", "market_quotes": len(quote_store)}

    @app.get("/api/demo/quotes", dependencies=[Depends(authenticated)])
    @app.get("/quotes", dependencies=[Depends(authenticated)])
    def list_quotes():
        snapshot = quote_snapshot()
        return {
            "count": len(snapshot),
            "quotes": [
                {
                    "symbol": quote.symbol,
                    "bid": str(quote.bid),
                    "ask": str(quote.ask),
                    "timestamp": quote.timestamp.isoformat(),
                    "marketState": quote.market_state,
                    "stale": quote.stale,
                }
                for _, quote in sorted(snapshot.items())
            ],
        }

    @app.get("/api/demo/account", dependencies=[Depends(authenticated)])
    @app.get("/account", dependencies=[Depends(authenticated)])
    def account_summary():
        return account_out(engine)

    @app.patch("/api/demo/account", dependencies=[Depends(authenticated)])
    @app.patch("/account", dependencies=[Depends(authenticated)])
    def update_account(body: UpdateAccountBody):
        current = engine.account.settings
        settings = guarded(lambda: AccountSettings(
            current.leverage if body.leverage is None else body.leverage,
            current.stop_out_level if body.stop_out_level is None else decimal_value(body.stop_out_level, field="stop_out_level"),
            current.margin_call_level if body.margin_call_level is None else decimal_value(body.margin_call_level, field="margin_call_level"),
            body.name if "name" in body.model_fields_set else current.name,
        ))
        guarded(lambda: engine.update_settings(settings, quote_snapshot()))
        return account_summary()

    @app.post("/api/demo/account/reset", dependencies=[Depends(authenticated)])
    @app.post("/account/reset", dependencies=[Depends(authenticated)])
    def reset_account(body: ResetAccountBody):
        guarded(lambda: engine.reset(body.balance))
        return account_summary()

    @app.delete("/api/demo/account", dependencies=[Depends(authenticated)])
    @app.delete("/account", dependencies=[Depends(authenticated)])
    def delete_account(
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
        x_demo_key: str | None = Header(default=None, alias="X-Demo-Key"),
    ):
        if registry is not None:
            current_engine = engine.current
            if current_engine is not None:
                guarded(lambda: registry.revoke_account(current_engine.account.account_id))
                if auth_service is not None:
                    auth_service.disable_account(current_engine.account.account_id)
            else:
                guarded(lambda: registry.delete_account(x_api_key or x_demo_key or ""))
        else:
            guarded(engine.delete)
        return Response(status_code=204)

    @app.get("/api/demo/instruments")
    @app.get("/instruments")
    def list_instruments():
        return [{"symbol": x.instrument.symbol, "contractSize": str(x.instrument.contract_size),
                 "profitCurrency": x.instrument.profit_currency, "minVolume": str(x.instrument.min_volume),
                 "volumeStep": str(x.instrument.volume_step), "maxVolume": str(min(x.instrument.max_volume, Decimal("1"))),
                 "digits": x.instrument.digits, "source": x.source, "tradable": x.tradable,
                 "leverage": x.leverage, "marginPerLot": str(x.margin_per_lot) if x.margin_per_lot is not None else None}
                for x in catalogue.list()]

    @app.get("/api/demo/instruments/{symbol}")
    @app.get("/instruments/{symbol}")
    def get_instrument(symbol: str):
        item = guarded(lambda: catalogue.get(symbol))
        i = item.instrument
        return {"symbol": i.symbol, "contractSize": str(i.contract_size), "profitCurrency": i.profit_currency,
                "minVolume": str(i.min_volume), "volumeStep": str(i.volume_step), "maxVolume": str(min(i.max_volume, Decimal("1"))),
                "digits": i.digits, "source": item.source, "tradable": item.tradable,
                "leverage": item.leverage, "marginPerLot": str(item.margin_per_lot) if item.margin_per_lot is not None else None}

    @app.post("/api/demo/orders", status_code=201, dependencies=[Depends(authenticated)])
    @app.post("/orders", status_code=201, dependencies=[Depends(authenticated)])
    def place_order(body: PlaceOrderBody, idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
        try:
            item = catalogue.get(body.symbol, tradable_only=True)
        except KeyError as exc:
            raise HTTPException(status_code=400, detail="unknown_symbol") from exc
        request = guarded(lambda: OrderRequest(
            item.instrument, Side(body.side), OrderType(body.type), decimal_value(body.volume, field="volume"),
            decimal_value(body.price, field="price") if body.price is not None else None,
            decimal_value(body.stop_loss, field="stop_loss") if body.stop_loss is not None else None,
            decimal_value(body.take_profit, field="take_profit") if body.take_profit is not None else None, body.comment,
        ))

        # A market order requires a connected feed and a confirmed subscription
        # for its own symbol. Pending orders retain their existing placement rules.
        runtime = getattr(app.state, "trading_runtime", None)
        feed_client = getattr(runtime, "client", None) if runtime is not None else None
        if feed_client is not None and body.type == "market":
            if not getattr(feed_client, "connected", False):
                raise HTTPException(
                    status_code=503,
                    detail="feed_disconnected: market-data connection to the broker is unavailable",
                )
            quote_status_reader = getattr(feed_client, "quote_status", None)
            if callable(quote_status_reader):
                try:
                    quote_status = quote_status_reader(body.symbol.upper())
                except Exception as exc:
                    logger.exception("Could not read quote validation status for order %s", body.symbol)
                    raise HTTPException(
                        status_code=503,
                        detail="quote_status_unavailable: market quote validation status is unavailable",
                    ) from exc
                if isinstance(quote_status, dict) and quote_status.get("invalid"):
                    raise HTTPException(
                        status_code=502,
                        detail=f"invalid_quote: the latest upstream quote for {body.symbol.upper()} failed validation",
                    )
            status_reader = getattr(feed_client, "subscription_status", None)
            if callable(status_reader):
                try:
                    feed_status = status_reader()
                except Exception as exc:
                    logger.exception("Could not read market-data subscription status for order %s", body.symbol)
                    raise HTTPException(
                        status_code=503,
                        detail="feed_subscription_unconfirmed: market-data subscription status is unavailable",
                    ) from exc
                confirmed_symbols = set(feed_status.get("confirmed_symbols", ())) if isinstance(feed_status, dict) else set()
                if body.symbol.upper() not in confirmed_symbols:
                    raise HTTPException(
                        status_code=503,
                        detail=f"feed_subscription_unconfirmed: live quote subscription is not confirmed for {body.symbol.upper()}",
                    )
            elif not getattr(feed_client, "subscription_confirmed", False):
                raise HTTPException(
                    status_code=503,
                    detail="feed_subscription_unconfirmed: market-data subscriptions are not confirmed",
                )

        result = guarded(lambda: engine.place_order(request, quote_snapshot(), idempotency_key=idempotency_key))
        if hasattr(result, "request"):
            return {"order": order_out(result), "position": None, "account": account_summary()}
        return {"order": None, "position": guarded(lambda: position_out(result)), "account": account_summary()}

    @app.get("/api/demo/orders", dependencies=[Depends(authenticated)])
    @app.get("/orders", dependencies=[Depends(authenticated)])
    def list_orders():
        return [order_out(x) for x in engine.pending_orders]

    @app.patch("/api/demo/orders/{order_id}", dependencies=[Depends(authenticated)])
    @app.patch("/orders/{order_id}", dependencies=[Depends(authenticated)])
    def modify_order(order_id: str, body: ModifyOrderBody):
        result = guarded(lambda: engine.modify_order(order_id, price=body.price, volume=body.volume,
                                                     stop_loss=body.stop_loss, take_profit=body.take_profit))
        return order_out(result)

    @app.delete("/api/demo/orders/{order_id}", dependencies=[Depends(authenticated)])
    @app.delete("/orders/{order_id}", dependencies=[Depends(authenticated)])
    def cancel_order(order_id: str):
        result = guarded(lambda: engine.cancel_order(order_id))
        return order_out(result)

    @app.get("/api/demo/positions", dependencies=[Depends(authenticated)])
    @app.get("/positions", dependencies=[Depends(authenticated)])
    def list_positions():
        return [guarded(lambda: position_out(x)) for x in engine.positions]

    @app.patch("/api/demo/positions/{position_id}", dependencies=[Depends(authenticated)])
    @app.patch("/positions/{position_id}", dependencies=[Depends(authenticated)])
    def modify_position(position_id: str, body: ModifyPositionBody):
        result = guarded(lambda: engine.modify_position(position_id, stop_loss=body.stop_loss,
                                                        take_profit=body.take_profit))
        return position_out(result)

    @app.post("/api/demo/positions/{position_id}/close", dependencies=[Depends(authenticated)])
    @app.post("/positions/{position_id}/close", dependencies=[Depends(authenticated)])
    def close_position_route(position_id: str, body: ClosePositionBody,
                             idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
        # Resolve a previous successful close before checking the live position or quote.
        # A retry must remain successful even though the original position is now closed.
        if idempotency_key:
            fingerprint = engine.idempotency_fingerprint("close_position", {
                "position_id": position_id, "volume": str(body.volume) if body.volume is not None else None,
            })
            try:
                previous = engine.get_idempotency_result(idempotency_key, fingerprint)
            except ValueError as exc:
                raise HTTPException(status_code=409, detail="idempotency_key_conflict") from exc
            if previous is not None:
                from .engine import ClosedTrade
                if isinstance(previous, ClosedTrade) and previous.position_id == position_id:
                    return {"deals": [trade_out(previous)], "account": account_summary()}
                raise HTTPException(status_code=409, detail="idempotency_key_conflict")
        opened = next((x for x in engine.positions if x.position_id == position_id), None)
        if opened is None:
            raise HTTPException(status_code=404, detail="not_found")
        quote = quote_snapshot().get(opened.position.instrument.symbol)
        if quote is None:
            raise HTTPException(status_code=422, detail="missing_market_quote")
        result = guarded(lambda: engine.close(position_id, quote, body.volume, idempotency_key=idempotency_key))
        return {"deals": [trade_out(result)], "account": account_summary()}

    @app.post("/api/demo/positions/close-all", dependencies=[Depends(authenticated)])
    @app.post("/positions/close-all", dependencies=[Depends(authenticated)])
    def close_all_positions():
        results = guarded(lambda: engine.close_all(quote_snapshot()))
        return {"deals": [trade_out(x) for x in results], "account": account_summary()}

    @app.get("/api/demo/history", dependencies=[Depends(authenticated)])
    @app.get("/history", dependencies=[Depends(authenticated)])
    def list_history(limit: int = 100, before: str | None = None):
        if not 1 <= limit <= 500:
            raise HTTPException(status_code=422, detail="limit must be between 1 and 500")
        history = list(engine.history)
        # Older persisted deals may predate the openTime history field. Recover
        # their entry time from the original position_opened event when available.
        opened_at_by_position = {
            event.aggregate_id: event.occurred_at
            for event in engine.events
            if event.event_type == "position_opened"
        }
        if before is not None:
            index = next((i for i, trade in enumerate(history) if trade.deal_id == before), None)
            if index is None:
                raise HTTPException(status_code=404, detail="not_found")
            history = history[:index]
        return [
            trade_out(x, opened_at_by_position.get(x.position_id))
            for x in reversed(history[-limit:])
        ]

    @app.websocket("/api/demo/ws/events")
    @app.websocket("/ws/events")
    async def account_event_stream(websocket: WebSocket, after: int = 0):
        origin = websocket.headers.get("origin")
        if origin and not is_allowed_origin(origin):
            await websocket.close(code=1008)
            return
        key = websocket.headers.get("X-API-Key") or websocket.headers.get("X-Demo-Key")
        raw_ticket = websocket.query_params.get("ticket")
        if raw_ticket:
            event_engine = consume_ws_ticket(raw_ticket)
            if event_engine is None:
                await websocket.close(code=4401)
                return
            key = None
        elif registry is not None:
            try:
                event_engine = registry.get_engine(key or "")
            except (KeyError, RuntimeError):
                await websocket.close(code=4401)
                return
        else:
            if not key or not hmac.compare_digest(key, api_key):
                await websocket.close(code=4401)
                return
            event_engine = engine
        await websocket.accept()
        last_sequence = max(0, after)
        event_account_id = event_engine.account.account_id
        last_account_sent = 0.0
        last_account_touch = 0.0
        try:
            while True:
                if event_engine.store is not None:
                    event_rows = event_engine.store.load_events_after(
                        event_engine.account.account_id, last_sequence, limit=500
                    )
                    for event in event_rows:
                        await websocket.send_json({
                            "type": event["event_type"], "sequence": event["sequence"],
                            "event_type": event["event_type"], "occurred_at": event["occurred_at"],
                            "aggregate_id": event["aggregate_id"], "payload": event["payload"],
                        })
                        last_sequence = event["sequence"]
                else:
                    for event in event_engine.events:
                        if event.sequence <= last_sequence:
                            continue
                        await websocket.send_json({
                            "type": event.event_type, "sequence": event.sequence, "event_type": event.event_type,
                            "occurred_at": event.occurred_at.isoformat(),
                            "aggregate_id": event.aggregate_id, "payload": dict(event.payload),
                        })
                        last_sequence = event.sequence
                if event_engine._deleted:
                    break
                now = asyncio.get_running_loop().time()
                if registry is not None and now - last_account_touch >= 60.0:
                    try:
                        if key:
                            registry.get_engine(key)
                        else:
                            registry.touch_account(event_engine.account.account_id)
                    except KeyError:
                        break
                    last_account_touch = now
                if now - last_account_sent >= 1.0:
                    try:
                        if registry is not None:
                            event_engine = registry.get_engine_by_id(event_account_id)
                        await websocket.send_json({"type": "ReceiveAccount", "account": account_out(event_engine)})
                    except KeyError:
                        break
                    except HTTPException:
                        pass
                    last_account_sent = now
                await asyncio.sleep(0.1)
        except WebSocketDisconnect:
            # A client disconnect is a normal end to this connection.
            return
        except Exception:
            # Isolate a failing account replay/SQLite read from the ASGI server.
            # A broken event stream should close this client, not take down the
            # process or produce an unhandled ASGI task exception.
            logger.exception("WebSocket account event stream failed for account %s", event_account_id)
            try:
                await websocket.close(code=1011, reason="event stream temporarily unavailable")
            except Exception:
                # The peer may have disconnected while the failure was handled.
                pass

    class RequestBodyLimitMiddleware:
        """Bound HTTP request bodies, including chunked requests."""

        def __init__(self, app, *, max_body_bytes: int):
            self.application = app
            self.max_body_bytes = max_body_bytes

        async def __call__(self, scope, receive, send):
            if scope["type"] != "http" or scope.get("method") in {"GET", "HEAD", "OPTIONS"}:
                await self.application(scope, receive, send)
                return

            chunks = []
            total = 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                if message["type"] != "http.request":
                    continue
                chunk = message.get("body", b"")
                total += len(chunk)
                if total > self.max_body_bytes:
                    body = b'{"detail":"request_body_too_large"}'
                    await send({
                        "type": "http.response.start",
                        "status": 413,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode("ascii")),
                        ],
                    })
                    await send({"type": "http.response.body", "body": body})
                    return
                chunks.append(message)
                if not message.get("more_body", False):
                    break

            replay = iter(chunks)

            async def receive_buffered():
                try:
                    return next(replay)
                except StopIteration:
                    return {"type": "http.request", "body": b"", "more_body": False}

            await self.application(scope, receive_buffered, send)

    app.add_middleware(
        RequestBodyLimitMiddleware,
        max_body_bytes=max_request_body_bytes,
    )
    return app
