from .accounts import AccountSettings, TradingAccount
from .catalogue import BiquoteDemoInstrumentProvider, FXRate, FXRateBook, InstrumentCatalogue, InstrumentMetadata
from .domain import Instrument, Position, Quote, Side
from .engine import ClosedTrade, TradeEvent, TradingEngine
from .market_data import QuoteStore, QuoteUpdate, normalize_tick, parse_timestamp
from .orders import OpenPosition, OrderRequest, OrderStatus, OrderType, PendingOrder
from .persistence import SQLiteStateStore
from .registry import AccountLimitError, AccountRegistry, CreatedAccount
from .runtime import TradingRuntime
from .signalr import BiquoteHistoryBackfill, BiquoteTickClient
from .valuation import AccountMetrics, calculate_account_metrics, calculate_margin, calculate_position_pnl

def create_app(*args, **kwargs):
    """Lazily import the optional FastAPI application factory."""
    from .api import create_app as factory
    return factory(*args, **kwargs)


def create_service(*args, **kwargs):
    """Lazily import the optional environment-driven ASGI service factory."""
    from .service import create_service as factory
    return factory(*args, **kwargs)


__all__ = [
    "AccountMetrics", "AccountLimitError", "AccountRegistry", "AccountSettings", "BiquoteDemoInstrumentProvider", "BiquoteHistoryBackfill", "BiquoteTickClient", "ClosedTrade", "CreatedAccount",
    "FXRate", "FXRateBook", "Instrument", "InstrumentCatalogue",
    "InstrumentMetadata", "OpenPosition", "OrderRequest", "OrderStatus",
    "OrderType", "PendingOrder", "Position", "Quote", "QuoteStore",
    "QuoteUpdate", "SQLiteStateStore", "Side", "TradeEvent", "TradingAccount", "TradingEngine", "TradingRuntime",
    "calculate_account_metrics", "calculate_margin", "calculate_position_pnl", "create_app",
    "normalize_tick", "parse_timestamp", "create_service",
]
