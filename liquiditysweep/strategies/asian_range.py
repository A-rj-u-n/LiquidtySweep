from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from .base import PIP_SIZE, SignalPlan, atr_last, build_plan


class AsianRangeStrategy:
    """Strategy B: Asian Session (00:00-07:00 UTC) London Open fakeout / sweep."""
    name = "asian_range_fakeout"

    def evaluate(
        self,
        h1_candles,
        m15_candles,
        m5_candles,
        pip_size: float = PIP_SIZE,
    ) -> Optional[SignalPlan]:
        if len(m15_candles) < 35:
            return None
        bar = m15_candles[-1]
        dt = datetime.fromtimestamp(bar.timestamp_ms / 1000.0, tz=timezone.utc)
        # Only trade London Open window (07:15 to 11:00 UTC)
        if not (7 * 60 + 15 <= dt.hour * 60 + dt.minute <= 11 * 60):
            return None

        day_start = datetime(dt.year, dt.month, dt.day, 0, 0, tzinfo=timezone.utc)
        asian_end = datetime(dt.year, dt.month, dt.day, 7, 0, tzinfo=timezone.utc)
        ds_ms = int(day_start.timestamp() * 1000)
        ae_ms = int(asian_end.timestamp() * 1000)

        asian_bars = [c for c in m15_candles if ds_ms <= c.timestamp_ms < ae_ms]
        if len(asian_bars) < 20:
            return None

        a_high = max(c.high for c in asian_bars)
        a_low = min(c.low for c in asian_bars)
        range_pips = (a_high - a_low) / pip_size
        if not (12.0 <= range_pips <= 40.0):
            return None

        m15_atr = atr_last(m15_candles[:-1], 14)
        if m15_atr is None:
            return None

        # Bearish fakeout: wicked above Asian high, closed back inside
        if bar.high > a_high and bar.close < a_high and bar.close < bar.open:
            sl = bar.high + 0.15 * m15_atr
            return build_plan(
                self.name,
                "bearish",
                bar.timestamp_ms,
                bar.close,
                sl,
                f"Asian High fakeout ({range_pips:.1f}p range)",
                pip_size=pip_size,
            )

        # Bullish fakeout: wicked below Asian low, closed back inside
        if bar.low < a_low and bar.close > a_low and bar.close > bar.open:
            sl = bar.low - 0.15 * m15_atr
            return build_plan(
                self.name,
                "bullish",
                bar.timestamp_ms,
                bar.close,
                sl,
                f"Asian Low fakeout ({range_pips:.1f}p range)",
                pip_size=pip_size,
            )

        return None