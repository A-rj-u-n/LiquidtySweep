from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

PIP_SIZE = 0.0001

def pip_size_for(symbol: str) -> float:
    s = symbol.upper()
    if "XAU" in s or "GOLD" in s:
        return 0.1
    if "JPY" in s:
        return 0.01
    return 0.0001

M5_MS = 300_000
M15_MS = 900_000
H1_MS = 3_600_000


@dataclass(frozen=True)
class SignalPlan:
    strategy: str
    direction: str          # "bullish" or "bearish"
    timestamp_ms: int       # trigger candle open time
    entry_ref: float        # reference close price
    stop_loss: float
    take_profit: float
    risk_pips: float
    reason: str


def ema(values: list[float], period: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * len(values)
    if len(values) < period:
        return out
    k = 2.0 / (period + 1)
    cur = sum(values[:period]) / period
    out[period - 1] = cur
    for i in range(period, len(values)):
        cur = values[i] * k + cur * (1.0 - k)
        out[i] = cur
    return out


def rsi(values: list[float], period: int = 14) -> Optional[float]:
    if len(values) < period + 1:
        return None
    gains, losses = [], []
    for i in range(-period, 0):
        diff = values[i] - values[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def atr_last(candles, period: int = 14) -> Optional[float]:
    if len(candles) < period + 1:
        return None
    trs = []
    for i in range(-period, 0):
        c = candles[i]
        prev_close = candles[i - 1].close
        trs.append(max(c.high - c.low, abs(c.high - prev_close), abs(c.low - prev_close)))
    return sum(trs) / period


def in_active_session(timestamp_ms: int) -> bool:
    """London Open (07:00-10:30 UTC) and London-NY Overlap (12:30-16:30 UTC)."""
    dt = datetime.fromtimestamp(timestamp_ms / 1000.0, tz=timezone.utc)
    mins = dt.hour * 60 + dt.minute
    london_open = 7 * 60 <= mins <= 10 * 60 + 30
    ny_overlap = 12 * 60 + 30 <= mins <= 16 * 60 + 30
    return london_open or ny_overlap


def build_plan(
    strategy: str,
    direction: str,
    timestamp_ms: int,
    entry_ref: float,
    stop_loss: float,
    reason: str,
    rr: float = 2.0,
    min_pips: float = 8.0,
    max_pips: float = 25.0,
    pip_size: float = PIP_SIZE,
) -> Optional[SignalPlan]:
    if direction == "bullish" and stop_loss >= entry_ref:
        return None
    if direction == "bearish" and stop_loss <= entry_ref:
        return None
    risk = abs(entry_ref - stop_loss)
    risk_pips = risk / pip_size
    if not (min_pips <= risk_pips <= max_pips):
        return None
    tp = entry_ref + risk * rr if direction == "bullish" else entry_ref - risk * rr
    return SignalPlan(
        strategy=strategy,
        direction=direction,
        timestamp_ms=timestamp_ms,
        entry_ref=entry_ref,
        stop_loss=stop_loss,
        take_profit=tp,
        risk_pips=round(risk_pips, 2),
        reason=reason,
    )