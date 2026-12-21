"""JSON-safe serialization for durable engine snapshots."""
from __future__ import annotations

from decimal import Decimal

from .accounts import AccountSettings, AccountStatus
from .domain import Instrument, Position, Quote, Side
from .orders import OpenPosition, OrderRequest, OrderStatus, OrderType, PendingOrder


def _instrument_out(i):
    return {"symbol": i.symbol, "contract_size": str(i.contract_size), "profit_currency": i.profit_currency,
            "min_volume": str(i.min_volume), "volume_step": str(i.volume_step), "max_volume": str(i.max_volume),
            "digits": i.digits, "tradable": i.tradable}


def _instrument_in(d):
    return Instrument(d["symbol"], Decimal(d["contract_size"]), d["profit_currency"], Decimal(d["min_volume"]),
                      Decimal(d["volume_step"]), Decimal(d["max_volume"]), int(d["digits"]), bool(d["tradable"]))


def _position_out(p):
    return {"instrument": _instrument_out(p.instrument), "side": p.side.value, "volume": str(p.volume),
            "entry_price": str(p.entry_price), "leverage": p.leverage}


def _position_in(d):
    return Position(_instrument_in(d["instrument"]), Side(d["side"]), Decimal(d["volume"]),
                    Decimal(d["entry_price"]), int(d["leverage"]))


def _request_out(r):
    return {"instrument": _instrument_out(r.instrument), "side": r.side.value, "order_type": r.order_type.value,
            "volume": str(r.volume), "price": str(r.price) if r.price is not None else None,
            "stop_loss": str(r.stop_loss) if r.stop_loss is not None else None,
            "take_profit": str(r.take_profit) if r.take_profit is not None else None, "comment": r.comment}


def _request_in(d):
    return OrderRequest(_instrument_in(d["instrument"]), Side(d["side"]), OrderType(d["order_type"]),
                        Decimal(d["volume"]), Decimal(d["price"]) if d["price"] is not None else None,
                        Decimal(d["stop_loss"]) if d["stop_loss"] is not None else None,
                        Decimal(d["take_profit"]) if d["take_profit"] is not None else None, d["comment"])


def _idempotency_out(value):
    from .engine import ClosedTrade
    if isinstance(value, OpenPosition):
        return {"kind": "position", "position": _position_out(value.position), "position_id": value.position_id,
                "stop_loss": str(value.stop_loss) if value.stop_loss is not None else None,
                "take_profit": str(value.take_profit) if value.take_profit is not None else None,
                "opened_at": value.opened_at.isoformat(), "commission_remaining": str(value.commission_remaining)}
    if isinstance(value, PendingOrder):
        return {"kind": "order", "request": _request_out(value.request), "order_id": value.order_id,
                "created_at": value.created_at.isoformat(), "status": value.status.value}
    if isinstance(value, ClosedTrade):
        return {"kind": "trade", "position_id": value.position_id, "symbol": value.symbol, "side": value.side.value,
                "volume": str(value.volume), "entry_price": str(value.entry_price), "exit_price": str(value.exit_price),
                "realized_profit": str(value.realized_profit), "reason": value.reason,
                "closed_at": value.closed_at.isoformat(), "deal_id": value.deal_id,
                "commission": str(value.commission),
                "opened_at": value.opened_at.isoformat() if value.opened_at is not None else None}
    raise TypeError("unsupported idempotency result")


def dump_engine(engine):
    account = engine.account
    return {
        "account": {
            "account_id": account.account_id, "balance": str(account.balance), "initial_balance": str(account.initial_balance),
            "currency": account.currency, "version": account.version, "created_at": account.created_at,
            "status": account.status.value,
            "settings": {"leverage": account.settings.leverage, "stop_out_level": str(account.settings.stop_out_level),
                         "margin_call_level": str(account.settings.margin_call_level), "name": account.settings.name},
        },
        "positions": [{"position": _position_out(x.position), "position_id": x.position_id,
                       "stop_loss": str(x.stop_loss) if x.stop_loss is not None else None,
                       "take_profit": str(x.take_profit) if x.take_profit is not None else None,
                       "opened_at": x.opened_at.isoformat(), "commission_remaining": str(x.commission_remaining)} for x in engine._positions.values()],
        "pending": [{"request": _request_out(x.request), "order_id": x.order_id,
                     "created_at": x.created_at.isoformat(), "status": x.status.value}
                    for x in engine._pending.values()],
        "quotes": [{"symbol": q.symbol, "bid": str(q.bid), "ask": str(q.ask),
                    "timestamp": q.timestamp.isoformat(), "market_state": q.market_state, "stale": q.stale}
                   for q in engine._latest_quotes.values()],
        "_idempotency_delta": {
            key: {
                "result": _idempotency_out(engine._idempotency[key]),
                "fingerprint": getattr(engine, "_idempotency_fingerprints", {}).get(key),
            }
            for key in getattr(engine, "_idempotency_dirty", set())
        },
        "margin_call_active": engine._margin_call_active,
        "deleted": engine._deleted,
    }


def restore_engine(engine, data, event_rows):
    from datetime import datetime
    from .engine import ClosedTrade, TradeEvent
    account = data["account"]
    engine.account.balance = Decimal(account["balance"])
    engine.account.initial_balance = Decimal(account.get("initial_balance", account["balance"]))
    engine.account.currency = account["currency"]
    engine.account.status = AccountStatus(account.get("status", "ACTIVE"))
    engine.account.version = int(account["version"])
    engine.account.created_at = account.get("created_at")
    s = account["settings"]
    engine.account.settings = AccountSettings(int(s["leverage"]), Decimal(s["stop_out_level"]),
                                              Decimal(s["margin_call_level"]), s["name"])
    engine._positions = {}
    for x in data["positions"]:
        engine._positions[x["position_id"]] = OpenPosition(
            _position_in(x["position"]), x["position_id"],
            Decimal(x["stop_loss"]) if x["stop_loss"] is not None else None,
            Decimal(x["take_profit"]) if x["take_profit"] is not None else None,
            datetime.fromisoformat(x["opened_at"]), Decimal(x.get("commission_remaining", "0")),
        )
    engine._pending = {}
    for x in data["pending"]:
        engine._pending[x["order_id"]] = PendingOrder(_request_in(x["request"]), x["order_id"],
                                                       datetime.fromisoformat(x["created_at"]), OrderStatus(x["status"]))
    engine._history = [ClosedTrade(x["position_id"], x["symbol"], Side(x["side"]), Decimal(x["volume"]),
                                   Decimal(x["entry_price"]), Decimal(x["exit_price"]), Decimal(x["realized_profit"]),
                                   x["reason"], datetime.fromisoformat(x["closed_at"]), x.get("deal_id"),
                                   Decimal(x.get("commission", "0")),
                                   datetime.fromisoformat(x["opened_at"]) if x.get("opened_at") else None)
                    for x in data.get("history", ())]
    engine._latest_quotes = {x["symbol"]: Quote(x["symbol"], Decimal(x["bid"]), Decimal(x["ask"]),
                                                datetime.fromisoformat(x["timestamp"]), x["market_state"], bool(x["stale"]))
                             for x in data["quotes"]}
    engine._events = [TradeEvent(int(x["sequence"]), x["event_type"], datetime.fromisoformat(x["occurred_at"]),
                                 x["aggregate_id"], x["payload"]) for x in event_rows]
    engine._margin_call_active = bool(data["margin_call_active"])
    engine._deleted = bool(data["deleted"])
    engine._idempotency = {}
    engine._idempotency_fingerprints = {}
    engine._idempotency_dirty = set()
    for key, stored in data.get("idempotency", {}).items():
        # New rows carry an input fingerprint; old rows remain readable and replayable.
        if isinstance(stored, dict) and "result" in stored:
            descriptor = stored["result"]
            engine._idempotency_fingerprints[key] = stored.get("fingerprint")
        else:
            descriptor = stored
            engine._idempotency_fingerprints[key] = None
        kind = descriptor["kind"]
        if kind == "position":
            engine._idempotency[key] = OpenPosition(
                _position_in(descriptor["position"]), descriptor["position_id"],
                Decimal(descriptor["stop_loss"]) if descriptor["stop_loss"] is not None else None,
                Decimal(descriptor["take_profit"]) if descriptor["take_profit"] is not None else None,
                datetime.fromisoformat(descriptor["opened_at"]), Decimal(descriptor.get("commission_remaining", "0")),
            )
        elif kind == "order":
            engine._idempotency[key] = PendingOrder(
                _request_in(descriptor["request"]), descriptor["order_id"],
                datetime.fromisoformat(descriptor["created_at"]), OrderStatus(descriptor["status"]),
            )
        elif kind == "trade":
            engine._idempotency[key] = ClosedTrade(
                descriptor["position_id"], descriptor["symbol"], Side(descriptor["side"]),
                Decimal(descriptor["volume"]), Decimal(descriptor["entry_price"]),
                Decimal(descriptor["exit_price"]), Decimal(descriptor["realized_profit"]),
                descriptor["reason"], datetime.fromisoformat(descriptor["closed_at"]), descriptor.get("deal_id"),
                Decimal(descriptor.get("commission", "0")),
                datetime.fromisoformat(descriptor["opened_at"]) if descriptor.get("opened_at") else None,
            )
