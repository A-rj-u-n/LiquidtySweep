from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional
from .base import PIP_SIZE, SignalPlan, atr_last, build_plan, ema, in_active_session


class SessionLiquiditySweepStrategy:
    """Strategy C (v2): PDH/PDL, Asian H/L, and London H/L sweeps + M15 i-1 impulse + fresh M5 BOS."""
    name = "session_liquidity_sweep"

    def evaluate(
        self,
        h1_candles,
        m15_candles,
        m5_candles,
        pip_size: float = PIP_SIZE,
    ) -> Optional[SignalPlan]:
        if len(h1_candles) < 55 or len(m15_candles) < 40 or len(m5_candles) < 20:
            return None
        m5_bar = m5_candles[-1]
        if not in_active_session(m5_bar.timestamp_ms):
            return None

        h1_closes = [c.close for c in h1_candles]
        h1_ema50 = ema(h1_closes, 50)[-1]
        if h1_ema50 is None:
            return None
        bias = "bullish" if h1_closes[-1] > h1_ema50 else "bearish"

        dt = datetime.fromtimestamp(m5_bar.timestamp_ms / 1000.0, tz=timezone.utc)
        today_start = datetime(dt.year, dt.month, dt.day, 0, 0, tzinfo=timezone.utc)
        prev_days_back = 3 if dt.weekday() == 0 else 1
        prev_day_start = today_start - timedelta(days=prev_days_back)
        prev_day_end = prev_day_start + timedelta(days=1)
        asian_end = datetime(dt.year, dt.month, dt.day, 7, 0, tzinfo=timezone.utc)
        london_end = datetime(dt.year, dt.month, dt.day, 12, 0, tzinfo=timezone.utc)

        ts_ms = int(today_start.timestamp() * 1000)
        pds_ms = int(prev_day_start.timestamp() * 1000)
        pde_ms = int(prev_day_end.timestamp() * 1000)
        ae_ms = int(asian_end.timestamp() * 1000)
        le_ms = int(london_end.timestamp() * 1000)

        high_levels, low_levels = [], []

        prev_day_bars = [c for c in h1_candles if pds_ms <= c.timestamp_ms < pde_ms]
        if len(prev_day_bars) >= 12:
            high_levels.append((max(c.high for c in prev_day_bars), "PDH"))
            low_levels.append((min(c.low for c in prev_day_bars), "PDL"))

        asian_bars = [c for c in m15_candles if ts_ms <= c.timestamp_ms < ae_ms]
        if len(asian_bars) >= 16:
            high_levels.append((max(c.high for c in asian_bars), "AsianH"))
            low_levels.append((min(c.low for c in asian_bars), "AsianL"))

        if dt.hour >= 12:
            london_bars = [c for c in m15_candles if ae_ms <= c.timestamp_ms < le_ms]
            if len(london_bars) >= 12:
                high_levels.append((max(c.high for c in london_bars), "LondonH"))
                low_levels.append((min(c.low for c in london_bars), "LondonL"))

        m15_atr = atr_last(m15_candles[:-4], 14)
        if m15_atr is None or m15_atr <= 0:
            return None

        recent = m15_candles[-6:]
        sweep_extreme = None
        fvg_close_ms = None
        swept_label = ""

        for idx in range(2, len(recent)):
            c0, c1, c2 = recent[idx - 2], recent[idx - 1], recent[idx]
            if abs(c1.close - c1.open) < 0.65 * m15_atr:
                continue

            if bias == "bullish" and c2.low > c0.high:
                for lvl, lbl in low_levels:
                    if (c0.low < lvl and c0.close > lvl) or (c1.low < lvl and c1.close > lvl):
                        sweep_extreme = min(c0.low, c1.low)
                        fvg_close_ms = c2.timestamp_ms + 900_000
                        swept_label = lbl
                        break
            elif bias == "bearish" and c2.high < c0.low:
                for lvl, lbl in high_levels:
                    if (c0.high > lvl and c0.close < lvl) or (c1.high > lvl and c1.close < lvl):
                        sweep_extreme = max(c0.high, c1.high)
                        fvg_close_ms = c2.timestamp_ms + 900_000
                        swept_label = lbl
                        break
            if sweep_extreme is not None:
                break

        if sweep_extreme is None or fvg_close_ms is None or m5_bar.timestamp_ms < fvg_close_ms:
            return None

        if bias == "bullish" and m5_bar.close > max(c.high for c in m5_candles[-4:-1]):
            sl = sweep_extreme - 0.10 * m15_atr
            return build_plan(
                self.name,
                "bullish",
                m5_bar.timestamp_ms,
                m5_bar.close,
                sl,
                f"{swept_label} sweep + M15 FVG + M5 BOS",
                pip_size=pip_size,
            )

        if bias == "bearish" and m5_bar.close < min(c.low for c in m5_candles[-4:-1]):
            sl = sweep_extreme + 0.10 * m15_atr
            return build_plan(
                self.name,
                "bearish",
                m5_bar.timestamp_ms,
                m5_bar.close,
                sl,
                f"{swept_label} sweep + M15 FVG + M5 BOS",
                pip_size=pip_size,
            )

        return None