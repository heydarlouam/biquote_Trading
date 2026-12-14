"""Optional authenticated FastAPI adapter for a single local demo account.

The HTTP layer is deliberately thin: all mutations delegate to TradingEngine.
Numeric financial values are accepted as decimal strings to avoid JSON float loss.
"""
import hmac
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Literal

from .accounts import AccountSettings
from .catalogue import InstrumentCatalogue
from .domain import Side
from .market_data import QuoteStore
from .orders import OrderRequest, OrderType


def create_app(engine, quote_store: QuoteStore, catalogue: InstrumentCatalogue, *, api_key: str):
    try:
        from fastapi import Depends, FastAPI, Header, HTTPException
        from pydantic import BaseModel, ConfigDict, StrictStr
    except ImportError as exc:
        raise RuntimeError("Install the optional API dependencies with pip install -e '.[api]'") from exc

    if not api_key or len(api_key) < 24:
        raise ValueError("api_key must be a non-empty secret of at least 24 characters")

    class StrictBody(BaseModel):
        model_config = ConfigDict(extra="forbid", populate_by_name=True)

    class PlaceOrderBody(StrictBody):
        symbol: str
        side: Literal["buy", "sell"]
        type: Literal["market", "limit", "stop"]
        volume: StrictStr
        price: StrictStr | None = None
        stop_loss: StrictStr | None = None
        take_profit: StrictStr | None = None
        comment: str = ""

    class ModifyOrderBody(StrictBody):
        price: StrictStr | None = None
        volume: StrictStr | None = None
        stop_loss: StrictStr | None = None
        take_profit: StrictStr | None = None

    class ModifyPositionBody(StrictBody):
        stop_loss: StrictStr | None = None
        take_profit: StrictStr | None = None

    class ClosePositionBody(StrictBody):
        volume: StrictStr | None = None

    class ResetAccountBody(StrictBody):
        balance: StrictStr | None = None

    class UpdateAccountBody(StrictBody):
        leverage: int
        stop_out_level: StrictStr
        margin_call_level: StrictStr
        name: str

    app = FastAPI(title="Local Demo Trading API", version="0.1.0")

    def authenticated(x_api_key: str | None = Header(default=None, alias="X-API-Key")):
        if not x_api_key or not hmac.compare_digest(x_api_key, api_key):
            raise HTTPException(status_code=401, detail="unauthorized")

    def guarded(call):
        try:
            return call()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="not_found") from exc
        except (ValueError, LookupError, InvalidOperation, TypeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    def quote_snapshot():
        return quote_store.snapshot()

    def order_out(order):
        req = order.request
        return {"id": order.order_id, "symbol": req.instrument.symbol, "side": req.side.value,
                "type": req.order_type.value, "volume": str(req.volume),
                "price": str(req.price) if req.price is not None else None,
                "stop_loss": str(req.stop_loss) if req.stop_loss is not None else None,
                "take_profit": str(req.take_profit) if req.take_profit is not None else None,
                "status": order.status.value, "created_at": order.created_at.isoformat()}

    def position_out(item):
        p = item.position
        return {"id": item.position_id, "symbol": p.instrument.symbol, "side": p.side.value,
                "volume": str(p.volume), "entry_price": str(p.entry_price), "leverage": p.leverage,
                "stop_loss": str(item.stop_loss) if item.stop_loss is not None else None,
                "take_profit": str(item.take_profit) if item.take_profit is not None else None,
                "opened_at": item.opened_at.isoformat()}

    def trade_out(trade):
        return {"position_id": trade.position_id, "symbol": trade.symbol, "side": trade.side.value,
                "volume": str(trade.volume), "entry_price": str(trade.entry_price),
                "exit_price": str(trade.exit_price), "realized_profit": str(trade.realized_profit),
                "reason": trade.reason, "closed_at": trade.closed_at.isoformat()}

    @app.get("/health")
    def health():
        return {"status": "ok", "market_quotes": len(quote_store)}

    @app.get("/account", dependencies=[Depends(authenticated)])
    def account_summary():
        metrics = guarded(lambda: engine.snapshot(quote_snapshot()))
        a = engine.account
        return {"id": a.account_id, "name": a.settings.name, "currency": a.currency,
                "balance": str(metrics.balance), "equity": str(metrics.equity),
                "margin": str(metrics.margin), "free_margin": str(metrics.free_margin),
                "margin_level": str(metrics.margin_level) if metrics.margin_level is not None else None,
                "floating_profit": str(metrics.floating_profit), "leverage": a.settings.leverage,
                "stop_out_level": str(a.settings.stop_out_level),
                "margin_call_level": str(a.settings.margin_call_level),
                "open_positions": len(engine.positions), "pending_orders": len(engine.pending_orders)}

    @app.patch("/account", dependencies=[Depends(authenticated)])
    def update_account(body: UpdateAccountBody):
        settings = guarded(lambda: AccountSettings(body.leverage, Decimal(body.stop_out_level),
                                                   Decimal(body.margin_call_level), body.name))
        guarded(lambda: engine.update_settings(settings, quote_snapshot()))
        return {"status": "updated"}

    @app.post("/account/reset", dependencies=[Depends(authenticated)])
    def reset_account(body: ResetAccountBody):
        guarded(lambda: engine.reset(body.balance))
        return {"status": "reset", "balance": str(engine.account.balance)}

    @app.delete("/account", dependencies=[Depends(authenticated)])
    def delete_account():
        guarded(engine.delete)
        return {"status": "deleted"}

    @app.get("/instruments", dependencies=[Depends(authenticated)])
    def list_instruments():
        return [{"symbol": x.instrument.symbol, "contract_size": str(x.instrument.contract_size),
                 "profit_currency": x.instrument.profit_currency, "min_volume": str(x.instrument.min_volume),
                 "volume_step": str(x.instrument.volume_step), "max_volume": str(x.instrument.max_volume),
                 "digits": x.instrument.digits, "source": x.source, "tradable": x.tradable,
                 "leverage": x.leverage, "margin_per_lot": str(x.margin_per_lot) if x.margin_per_lot is not None else None}
                for x in catalogue.list()]

    @app.get("/instruments/{symbol}", dependencies=[Depends(authenticated)])
    def get_instrument(symbol: str):
        item = guarded(lambda: catalogue.get(symbol))
        i = item.instrument
        return {"symbol": i.symbol, "contract_size": str(i.contract_size), "profit_currency": i.profit_currency,
                "min_volume": str(i.min_volume), "volume_step": str(i.volume_step), "max_volume": str(i.max_volume),
                "digits": i.digits, "source": item.source, "tradable": item.tradable,
                "leverage": item.leverage, "margin_per_lot": str(item.margin_per_lot) if item.margin_per_lot is not None else None}

    @app.post("/orders", dependencies=[Depends(authenticated)])
    def place_order(body: PlaceOrderBody, idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
        item = guarded(lambda: catalogue.get(body.symbol, tradable_only=True))
        request = OrderRequest(item.instrument, Side(body.side), OrderType(body.type), Decimal(body.volume),
                               Decimal(body.price) if body.price is not None else None,
                               Decimal(body.stop_loss) if body.stop_loss is not None else None,
                               Decimal(body.take_profit) if body.take_profit is not None else None,
                               body.comment)
        result = guarded(lambda: engine.place_order(request, quote_snapshot(), idempotency_key=idempotency_key))
        if hasattr(result, "request"):
            return order_out(result)
        return position_out(result)

    @app.get("/orders", dependencies=[Depends(authenticated)])
    def list_orders():
        return [order_out(x) for x in engine.pending_orders]

    @app.patch("/orders/{order_id}", dependencies=[Depends(authenticated)])
    def modify_order(order_id: str, body: ModifyOrderBody):
        result = guarded(lambda: engine.modify_order(order_id, price=body.price, volume=body.volume,
                                                     stop_loss=body.stop_loss, take_profit=body.take_profit))
        return order_out(result)

    @app.delete("/orders/{order_id}", dependencies=[Depends(authenticated)])
    def cancel_order(order_id: str):
        result = guarded(lambda: engine.cancel_order(order_id))
        return order_out(result)

    @app.get("/positions", dependencies=[Depends(authenticated)])
    def list_positions():
        return [position_out(x) for x in engine.positions]

    @app.patch("/positions/{position_id}", dependencies=[Depends(authenticated)])
    def modify_position(position_id: str, body: ModifyPositionBody):
        result = guarded(lambda: engine.modify_position(position_id, stop_loss=body.stop_loss,
                                                        take_profit=body.take_profit))
        return position_out(result)

    @app.post("/positions/{position_id}/close", dependencies=[Depends(authenticated)])
    def close_position_route(position_id: str, body: ClosePositionBody,
                             idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
        opened = next((x for x in engine.positions if x.position_id == position_id), None)
        if opened is None:
            raise HTTPException(status_code=404, detail="not_found")
        quote = quote_snapshot().get(opened.position.instrument.symbol)
        if quote is None:
            raise HTTPException(status_code=422, detail="missing_market_quote")
        result = guarded(lambda: engine.close(position_id, quote, body.volume, idempotency_key=idempotency_key))
        return trade_out(result)

    @app.post("/positions/close-all", dependencies=[Depends(authenticated)])
    def close_all_positions():
        results = guarded(lambda: engine.close_all(quote_snapshot()))
        return [trade_out(x) for x in results]

    @app.get("/history", dependencies=[Depends(authenticated)])
    def list_history(limit: int = 100):
        if not 1 <= limit <= 500:
            raise HTTPException(status_code=422, detail="limit must be between 1 and 500")
        return [trade_out(x) for x in reversed(engine.history[-limit:])]

    return app
