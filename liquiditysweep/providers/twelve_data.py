
from datetime import datetime, timezone
from typing import List

import requests

from .base import MarketDataProvider
from .models import Quote, Candle


class TwelveDataProvider(MarketDataProvider):
    name = "twelve_data"

    BASE_URL = "https://api.twelvedata.com"

    TIMEFRAME_MAP = {
        "M1": "1min",
        "M5": "5min",
        "M15": "15min",
        "M30": "30min",
        "H1": "1h",
        "H4": "4h",
    }

    def __init__(self, api_key: str, timeout: int = 15):
        if not api_key:
            raise ValueError("Twelve Data API key is required.")

        self.api_key = api_key
        self.timeout = timeout
        self.session = requests.Session()

    def _request(self, endpoint: str, params: dict) -> dict:
        request_params = {
            **params,
            "apikey": self.api_key,
        }

        response = self.session.get(
            f"{self.BASE_URL}/{endpoint}",
            params=request_params,
            timeout=self.timeout,
        )

        response.raise_for_status()
        payload = response.json()

        if not isinstance(payload, dict):
            raise RuntimeError("Unexpected Twelve Data response format.")

        if payload.get("status") == "error" or "code" in payload:
            raise RuntimeError(
                f"Twelve Data API error: {payload.get('message', payload)}"
            )

        return payload

    
    def get_quote(self, symbol: str) -> Quote:
        received_at = datetime.now(timezone.utc)

        payload = self._request(
            "quote",
            {"symbol": symbol},
        )

        if "close" not in payload:
            raise RuntimeError(
                "Twelve Data quote is missing its price."
            )

        # Prefer the latest quote timestamp when supplied.
        # Fall back to the interval timestamp conservatively.
        timestamp_value = (
            payload.get("last_quote_at")
            or payload.get("timestamp")
        )

        if timestamp_value is None:
            raise RuntimeError(
                "Twelve Data quote has no usable timestamp."
            )

        last_price = float(payload["close"])

        observed_at = datetime.fromtimestamp(
            int(timestamp_value),
            tz=timezone.utc,
        )

        return Quote(
            source=self.name,
            symbol=payload.get("symbol", symbol),
            last_price=last_price,
            observed_at_utc=observed_at,
            received_at_utc=received_at,
        )


    def get_candles(
        self,
        symbol: str,
        timeframe: str,
        limit: int,
    ) -> List[Candle]:

        if timeframe not in self.TIMEFRAME_MAP:
            raise ValueError(f"Unsupported timeframe: {timeframe}")

        if not 1 <= limit <= 5000:
            raise ValueError("Candle limit must be between 1 and 5000.")

        payload = self._request(
            "time_series",
            {
                "symbol": symbol,
                "interval": self.TIMEFRAME_MAP[timeframe],
                "outputsize": limit,
                "timezone": "UTC",
                "order": "asc",
            },
        )

        values = payload.get("values")

        if not isinstance(values, list):
            raise RuntimeError("Twelve Data returned no valid candle list.")

        received_at = datetime.now(timezone.utc)
        candles = []

        for item in values:
            candle_time = datetime.strptime(
                item["datetime"],
                "%Y-%m-%d %H:%M:%S",
            ).replace(tzinfo=timezone.utc)

            candles.append(
                Candle(
                    source=self.name,
                    symbol=payload.get("meta", {}).get("symbol", symbol),
                    timeframe=timeframe,
                    candle_time_utc=candle_time,
                    observed_at_utc=received_at,
                    open=float(item["open"]),
                    high=float(item["high"]),
                    low=float(item["low"]),
                    close=float(item["close"]),
                    volume=(
                        float(item["volume"])
                        if item.get("volume") not in (None, "")
                        else None
                    ),
                )
            )

        return candles

    def close(self):
        self.session.close()
