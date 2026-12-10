from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Optional
from .base import PIP_SIZE, SignalPlan, atr_last, build_plan, ema


def _rsi(closes: list[float], period: int = 14) -> Optional[float]:
    if len(closes) < period + 1:
        return None
    gains, losses = [], []
    for i in range(-period, 0):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


class AsianMeanReversionStrategy:
    """Candidate A: Asian session (00:30-06:30 UTC) M15 Bollinger Band + RSI rejection fade."""
    name = "asian_mean_reversion"

    def evaluate(
        self,
        h1_candles,
        m15_candles,
        m5_candles,
        pip_size: float = PIP_SIZE,
    ) -> Optional[SignalPlan]:
        if len(h1_candles) < 55 or len(m15_candles) < 30 or len(m5_candles) < 10:
            return None

        m5_bar = m5_candles[-1]
        m15_bar = m15_candles[-1]

        # Fire strictly once per completed M15 bar (the 3rd M5 bar closes the M15 candle)
        if m5_bar.timestamp_ms - m15_bar.timestamp_ms != 600_000:
            return None

        dt = datetime.fromtimestamp(m5_bar.timestamp_ms / 1000.0, tz=timezone.utc)
        mins = dt.hour * 60 + dt.minute
        if not (30 <= mins <= 390):  # 00:30 to 06:30 UTC
            return None

        # Regime filter: skip mean reversion if H1 is in a strong directional trend
        h1_closes = [c.close for c in h1_candles]
        h1_ema20 = ema(h1_closes, 20)[-1]
        h1_ema50 = ema(h1_closes, 50)[-1]
        h1_atr = atr_last(h1_candles, 14)
        if h1_ema20 is None or h1_ema50 is None or not h1_atr or h1_atr <= 0:
            return None
        if abs(h1_ema20 - h1_ema50) > 1.25 * h1_atr:
            return None

        m15_atr = atr_last(m15_candles[:-1], 14)
        if not m15_atr or m15_atr <= 0:
            return None

        m15_closes = [c.close for c in m15_candles]
        window = m15_closes[-20:]
        mean = sum(window) / 20.0
        variance = sum((x - mean) ** 2 for x in window) / 20.0
        std = math.sqrt(variance)
        if std <= 0:
            return None

        upper_bb = mean + 2.0 * std
        lower_bb = mean - 2.0 * std

        rsi_now = _rsi(m15_closes, 14)
        rsi_prev = _rsi(m15_closes[:-1], 14)
        if rsi_now is None or rsi_prev is None:
            return None

        bar_range = m15_bar.high - m15_bar.low
        if bar_range < 0.50 * m15_atr or bar_range <= 0:
            return None

        lower_wick = min(m15_bar.open, m15_bar.close) - m15_bar.low
        upper_wick = m15_bar.high - max(m15_bar.open, m15_bar.close)

        # Bullish fade: swept below lower BB, closed back inside with rejection wick
        if (
            m15_bar.low < lower_bb
            and lower_bb < m15_bar.close < mean
            and lower_wick >= 0.35 * bar_range
            and min(rsi_now, rsi_prev) <= 35.0
        ):
            sl = m15_bar.low - 0.15 * m15_atr
            return build_plan(
                self.name,
                "bullish",
                m5_bar.timestamp_ms,
                m5_bar.close,
                sl,
                f"Asian BB(20,2) lower fade + RSI {min(rsi_now, rsi_prev):.1f}",
                pip_size=pip_size,
            )

        # Bearish fade: swept above upper BB, closed back inside with rejection wick
        if (
            m15_bar.high > upper_bb
            and mean < m15_bar.close < upper_bb
            and upper_wick >= 0.35 * bar_range
            and max(rsi_now, rsi_prev) >= 65.0
        ):
            sl = m15_bar.high + 0.15 * m15_atr
            return build_plan(
                self.name,
                "bearish",
                m5_bar.timestamp_ms,
                m5_bar.close,
                sl,
                f"Asian BB(20,2) upper fade + RSI {max(rsi_now, rsi_prev):.1f}",
                pip_size=pip_size,
            )

        return None