
from dataclasses import dataclass
from datetime import datetime
from typing import Optional


def validate_timestamp(value: datetime, field_name: str):
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware.")


@dataclass(frozen=True)
class Quote:
    source: str
    symbol: str
    observed_at_utc: datetime
    received_at_utc: datetime
    bid: Optional[float] = None
    ask: Optional[float] = None
    last_price: Optional[float] = None

    def __post_init__(self):
        if not self.source or not self.symbol:
            raise ValueError("Source and symbol are required.")

        if self.bid is None and self.ask is None and self.last_price is None:
            raise ValueError("At least a last price or bid/ask is required.")

        if (self.bid is None) != (self.ask is None):
            raise ValueError("Bid and ask must either both be supplied or both be absent.")

        if self.bid is not None:
            if self.bid <= 0 or self.ask <= 0:
                raise ValueError("Bid and ask must be positive.")
            if self.ask < self.bid:
                raise ValueError("Ask cannot be lower than bid.")

        if self.last_price is not None and self.last_price <= 0:
            raise ValueError("Last price must be positive.")

        validate_timestamp(self.observed_at_utc, "observed_at_utc")
        validate_timestamp(self.received_at_utc, "received_at_utc")

    @property
    def spread(self) -> Optional[float]:
        if self.bid is None or self.ask is None:
            return None
        return self.ask - self.bid


@dataclass(frozen=True)
class Candle:
    source: str
    symbol: str
    timeframe: str
    candle_time_utc: datetime
    observed_at_utc: datetime
    open: float
    high: float
    low: float
    close: float
    volume: Optional[float] = None

    def __post_init__(self):
        if not self.source or not self.symbol or not self.timeframe:
            raise ValueError("Source, symbol and timeframe are required.")

        validate_timestamp(self.candle_time_utc, "candle_time_utc")
        validate_timestamp(self.observed_at_utc, "observed_at_utc")

        if min(self.open, self.high, self.low, self.close) <= 0:
            raise ValueError("OHLC prices must be positive.")

        if self.high < max(self.open, self.close, self.low):
            raise ValueError("Candle high is inconsistent.")

        if self.low > min(self.open, self.close, self.high):
            raise ValueError("Candle low is inconsistent.")

        if self.volume is not None and self.volume < 0:
            raise ValueError("Volume cannot be negative.")
