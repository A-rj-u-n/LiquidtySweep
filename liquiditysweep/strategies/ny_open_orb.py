from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone
from typing import Optional
from .base import PIP_SIZE, SignalPlan, atr_last, build_plan, ema


def _is_us_dst(dt_utc: datetime) -> bool:
    """Pure-Python US DST check (2nd Sunday of March to 1st Sunday of November)."""
    year = dt_utc.year
    mar1 = datetime(year, 3, 1, tzinfo=timezone.utc)
    first_sun_mar = 1 + (6 - mar1.weekday()) % 7
    dst_start = datetime(year, 3, first_sun_mar + 7, 7, 0, tzinfo=timezone.utc)

    nov1 = datetime(year, 11, 1, tzinfo=timezone.utc)
    first_sun_nov = 1 + (6 - nov1.weekday()) % 7
    dst_end = datetime(year, 11, first_sun_nov, 6, 0, tzinfo=timezone.utc)
    return dst_start <= dt_utc < dst_end


def _build_wide_plan(
    strategy: str,
    direction: str,
    timestamp_ms: int,
    entry_ref: float,
    stop_loss: float,
    reason: str,
    pip_size: float,
    rr: float = 2.0,
    min_pips: float = 3.0,
    max_pips: float = 300.0,
) -> Optional[SignalPlan]:
    """Builds a SignalPlan without FX 25-pip caps so Gold and Index ORB stops pass cleanly."""
    risk = abs(entry_ref - stop_loss)
    risk_pips = risk / pip_size if pip_size > 0 else 0.0
    if risk_pips < min_pips or risk_pips > max_pips:
        return None

    tp = entry_ref + risk * rr if direction == "bullish" else entry_ref - risk * rr
    dummy_sl = entry_ref - 10.0 * pip_size if direction == "bullish" else entry_ref + 10.0 * pip_size
    base_plan = build_plan(strategy, direction, timestamp_ms, entry_ref, dummy_sl, reason, pip_size=pip_size)
    if base_plan is None:
        return None

    updates = {
        "stop_loss": stop_loss,
        "take_profit": tp,
        "risk_pips": round(risk_pips, 2),
    }
    if hasattr(base_plan, "_replace"):
        return base_plan._replace(**updates)
    if dataclasses.is_dataclass(base_plan):
        return dataclasses.replace(base_plan, **updates)
    for k, v in updates.items():
        setattr(base_plan, k, v)
    return base_plan


class NYOpenORBStrategy:
    """Candidate B: 15-min NY Cash Open (9:30-9:45 ET) Opening Range Breakout + H1 EMA50 trend."""
    name = "ny_open_orb"

    def evaluate(
        self,
        h1_candles,
        m15_candles,
        m5_candles,
        pip_size: float = PIP_SIZE,
    ) -> Optional[SignalPlan]:
        if len(h1_candles) < 55 or len(m5_candles) < 35:
            return None

        m5_bar = m5_candles[-1]
        dt = datetime.fromtimestamp(m5_bar.timestamp_ms / 1000.0, tz=timezone.utc)
        open_hour_utc = 13 if _is_us_dst(dt) else 14

        or_start = datetime(dt.year, dt.month, dt.day, open_hour_utc, 30, tzinfo=timezone.utc)
        or_end = or_start + timedelta(minutes=15)        # 09:45 ET
        window_end = or_start + timedelta(minutes=120)   # 11:30 ET

        or_start_ms = int(or_start.timestamp() * 1000)
        or_end_ms = int(or_end.timestamp() * 1000)
        win_end_ms = int(window_end.timestamp() * 1000)

        # Only trigger after the 15-min OR finishes and before 11:30 ET
        if not (or_end_ms <= m5_bar.timestamp_ms < win_end_ms):
            return None

        or_bars = [c for c in m5_candles if or_start_ms <= c.timestamp_ms < or_end_ms]
        if len(or_bars) < 3:
            return None

        or_high = max(c.high for c in or_bars)
        or_low = min(c.low for c in or_bars)
        or_range = or_high - or_low
        if or_range <= 0:
            return None

        h1_closes = [c.close for c in h1_candles]
        h1_ema50 = ema(h1_closes, 50)[-1]
        h1_atr = atr_last(h1_candles, 14)
        if h1_ema50 is None or not h1_atr or h1_atr <= 0:
            return None

        # Filter out dead/choppy opens (<0.25x H1 ATR) and exhausted spikes (>1.50x H1 ATR)
        if not (0.25 * h1_atr <= or_range <= 1.50 * h1_atr):
            return None

        bias = "bullish" if h1_closes[-1] > h1_ema50 else "bearish"

        bar_range = m5_bar.high - m5_bar.low
        if bar_range <= 0 or abs(m5_bar.close - m5_bar.open) < 0.45 * bar_range:
            return None

        prior_post_or = [c for c in m5_candles[:-1] if or_end_ms <= c.timestamp_ms < m5_bar.timestamp_ms]

        if bias == "bullish" and m5_bar.close > or_high:
            if any(c.close > or_high for c in prior_post_or):
                return None  # Only take the first clean breakout
            sl = or_low - 0.10 * or_range
            return _build_wide_plan(
                self.name,
                "bullish",
                m5_bar.timestamp_ms,
                m5_bar.close,
                sl,
                f"NY 15m ORB long (OR={or_range / pip_size:.1f})",
                pip_size=pip_size,
            )

        if bias == "bearish" and m5_bar.close < or_low:
            if any(c.close < or_low for c in prior_post_or):
                return None
            sl = or_high + 0.10 * or_range
            return _build_wide_plan(
                self.name,
                "bearish",
                m5_bar.timestamp_ms,
                m5_bar.close,
                sl,
                f"NY 15m ORB short (OR={or_range / pip_size:.1f})",
                pip_size=pip_size,
            )

        return None