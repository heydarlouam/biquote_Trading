"""Pure valuation functions. FX rates are explicit inputs, never guessed."""
from dataclasses import dataclass
from decimal import Decimal
from .domain import Instrument, Position, Quote, Side, ZERO, decimal_value

@dataclass(frozen=True, slots=True)
class AccountMetrics:
    balance: Decimal
    floating_profit: Decimal
    equity: Decimal
    margin: Decimal
    free_margin: Decimal
    margin_level: Decimal | None

def calculate_margin(instrument: Instrument, volume, price, leverage: int, *, conversion_rate=Decimal("1")) -> Decimal:
    lots = instrument.validate_volume(volume)
    market_price = decimal_value(price, field="price")
    rate = decimal_value(conversion_rate, field="conversion_rate")
    if market_price <= ZERO or rate <= ZERO:
        raise ValueError("price and conversion_rate must be positive")
    if not 1 <= leverage <= 1000:
        raise ValueError("leverage must be between 1 and 1000")
    return lots * instrument.contract_size * market_price / Decimal(leverage) * rate

def calculate_position_pnl(position: Position, quote: Quote, *, conversion_rate=Decimal("1"), allow_stale: bool = False) -> Decimal:
    if quote.symbol != position.instrument.symbol:
        raise ValueError("quote symbol does not match position instrument")
    if (quote.stale or quote.market_state.lower() != "open") and not allow_stale:
        raise ValueError("quote is stale or market is not open")
    rate = decimal_value(conversion_rate, field="conversion_rate")
    if rate <= ZERO:
        raise ValueError("conversion_rate must be positive")
    close_price = quote.executable_price(position.side)
    if position.side is Side.BUY:
        raw = (close_price - position.entry_price) * position.volume * position.instrument.contract_size
    else:
        raw = (position.entry_price - close_price) * position.volume * position.instrument.contract_size
    return raw * rate

def calculate_account_metrics(*, balance, positions, quotes, conversion_rates=None) -> AccountMetrics:
    account_balance = decimal_value(balance, field="balance")
    rates = conversion_rates or {}
    floating = ZERO
    used_margin = ZERO
    for position in positions:
        symbol = position.instrument.symbol
        if symbol not in quotes:
            raise ValueError(f"missing quote for {symbol}")
        rate = rates.get(position.instrument.profit_currency, Decimal("1"))
        quote = quotes[symbol]
        floating += calculate_position_pnl(position, quote, conversion_rate=rate, allow_stale=True)
        used_margin += calculate_margin(
            position.instrument, position.volume, position.entry_price,
            position.leverage, conversion_rate=rate,
        )
    equity = account_balance + floating
    free_margin = equity - used_margin
    margin_level = equity / used_margin * Decimal("100") if used_margin else None
    return AccountMetrics(account_balance, floating, equity, used_margin, free_margin, margin_level)
