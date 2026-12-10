
from abc import ABC, abstractmethod
from typing import List

from .models import Quote, Candle


class MarketDataProvider(ABC):
    name: str

    @abstractmethod
    def get_quote(self, symbol: str) -> Quote:
        """Return the latest normalized bid/ask quote."""
        raise NotImplementedError

    @abstractmethod
    def get_candles(
        self,
        symbol: str,
        timeframe: str,
        limit: int
    ) -> List[Candle]:
        """Return normalized historical candles."""
        raise NotImplementedError

    @abstractmethod
    def close(self):
        """Release provider resources."""
        raise NotImplementedError
