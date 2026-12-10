from __future__ import annotations

import sqlite3
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional


DEFAULT_DATABASE = Path("data/dukascopy_ticks.db")

TIMEFRAMES = {
    "M5": 300_000,
    "M15": 900_000,
    "H1": 3_600_000,
    "H4": 14_400_000,
}


# ============================================================
# DATA MODELS
# ============================================================

@dataclass(frozen=True)
class CandleBar:
    timestamp_ms: int
    open: float
    high: float
    low: float
    close: float
    ask_open: float = 0.0
    ask_high: float = 0.0
    ask_low: float = 0.0
    ask_close: float = 0.0
    average_spread: float = 0.0
    maximum_spread: float = 0.0
    tick_count: int = 0


@dataclass(frozen=True)
class Swing:
    index: int
    timestamp_ms: int
    price: float
    kind: str


@dataclass(frozen=True)
class StructureEvent:
    timestamp_ms: int
    event: str
    direction: str
    level: float
    close: float
    swing_timestamp_ms: Optional[int] = None
    displacement: bool = False
    penetration_atr: Optional[float] = None
    reclaim_atr: Optional[float] = None
    quality: Optional[str] = None


@dataclass(frozen=True)
class FairValueGap:
    timestamp_ms: int
    direction: str
    lower: float
    upper: float
    midpoint: float
    mitigated: bool = False
    mitigated_timestamp_ms: Optional[int] = None


@dataclass(frozen=True)
class LiquidityPool:
    kind: str
    level: float
    touch_count: int
    first_swing_timestamp_ms: int
    last_swing_timestamp_ms: int
    confirmation_index: int
    swing_timestamps_ms: tuple[int, ...]


@dataclass
class StructureResult:
    timeframe: str
    candle_count: int
    bias: str
    latest_swing_high: Optional[float]
    latest_swing_low: Optional[float]
    events: list
    fair_value_gaps: list
    displacement_count: int
    liquidity_pools: list = None

    def __post_init__(self):
        if self.liquidity_pools is None:
            self.liquidity_pools = []

    def to_dict(self):
        return asdict(self)


# ============================================================
# HISTORICAL DATA
# ============================================================

def load_candles(
    timeframe: str,
    db_path=DEFAULT_DATABASE,
    completed_only=True,
):
    if timeframe not in TIMEFRAMES:
        raise ValueError(f"Unsupported timeframe: {timeframe}")

    connection = sqlite3.connect(db_path)

    try:
        query = """
            SELECT
                open_time_ms,
                bid_open,
                bid_high,
                bid_low,
                bid_close,
                ask_open,
                ask_high,
                ask_low,
                ask_close,
                average_spread,
                maximum_spread,
                tick_count
            FROM historical_candles
            WHERE timeframe = ?
        """

        params = [timeframe]

        if completed_only:
            query += " AND is_complete = 1"

        query += " ORDER BY open_time_ms ASC"

        rows = connection.execute(query, params).fetchall()

        return [
            CandleBar(
                timestamp_ms=row[0],
                open=row[1],
                high=row[2],
                low=row[3],
                close=row[4],
                ask_open=row[5],
                ask_high=row[6],
                ask_low=row[7],
                ask_close=row[8],
                average_spread=row[9],
                maximum_spread=row[10],
                tick_count=row[11],
            )
            for row in rows
        ]

    finally:
        connection.close()


# ============================================================
# VALIDATION
# ============================================================

def _validate_candles(candles, timeframe):
    if timeframe not in TIMEFRAMES:
        raise ValueError(f"Unsupported timeframe: {timeframe}")

    if not candles:
        return

    for candle in candles:
        if candle.timestamp_ms is None:
            raise ValueError("Candle timestamp cannot be None")

        values = (
            candle.open,
            candle.high,
            candle.low,
            candle.close,
        )

        if any(value is None or value <= 0 for value in values):
            raise ValueError("Candle OHLC prices must be positive")

        if candle.high < max(candle.open, candle.close, candle.low):
            raise ValueError("Candle high is inconsistent")

        if candle.low > min(candle.open, candle.close, candle.high):
            raise ValueError("Candle low is inconsistent")

    if any(
        candles[i].timestamp_ms >= candles[i + 1].timestamp_ms
        for i in range(len(candles) - 1)
    ):
        raise ValueError("Candles must be strictly time-ordered.")


# ============================================================
# ATR
# ============================================================

def calculate_atr(candles, period=14):
    """
    Simple rolling ATR.

    ATR at index i includes the true range of candle i.
    For decisions made on candle i, use atr_values[i - 1]
    to avoid using the current candle in its own threshold.
    """

    if period < 1:
        raise ValueError("ATR period must be at least 1")

    result = [None] * len(candles)
    true_ranges = []

    for i, candle in enumerate(candles):

        if i == 0:
            true_range = candle.high - candle.low
        else:
            previous_close = candles[i - 1].close

            true_range = max(
                candle.high - candle.low,
                abs(candle.high - previous_close),
                abs(candle.low - previous_close),
            )

        true_ranges.append(true_range)

        if len(true_ranges) >= period:
            result[i] = sum(true_ranges[-period:]) / period

    return result


# ============================================================
# CONFIRMED SWINGS
# ============================================================

def find_swings(candles, left=2, right=2):
    """
    Confirmed pivot swings.

    A pivot at index i becomes available only at i + right.
    Equal highs/lows are not treated as confirmed pivots.
    """

    if left < 1 or right < 1:
        raise ValueError("Swing left and right must be at least 1")

    highs = []
    lows = []

    for i in range(left, len(candles) - right):
        current = candles[i]

        left_bars = candles[i - left:i]
        right_bars = candles[i + 1:i + right + 1]

        is_high = (
            all(current.high > bar.high for bar in left_bars)
            and all(current.high > bar.high for bar in right_bars)
        )

        is_low = (
            all(current.low < bar.low for bar in left_bars)
            and all(current.low < bar.low for bar in right_bars)
        )

        if is_high:
            highs.append(
                Swing(
                    index=i,
                    timestamp_ms=current.timestamp_ms,
                    price=current.high,
                    kind="high",
                )
            )

        if is_low:
            lows.append(
                Swing(
                    index=i,
                    timestamp_ms=current.timestamp_ms,
                    price=current.low,
                    kind="low",
                )
            )

    return highs, lows


# ============================================================
# EQUAL HIGH / LOW LIQUIDITY POOLS
# ============================================================

def find_liquidity_pools(
    candles,
    swings,
    kind,
    atr_values=None,
    tolerance_atr=0.10,
    min_touches=2,
    swing_right=2,
):
    """
    Groups confirmed swing highs or lows into approximate
    equal-price liquidity pools.

    Pool tolerance is based on ATR at the swing candle.
    A pool is only available after its final swing is confirmed.
    """

    if kind not in ("high", "low"):
        raise ValueError("Liquidity pool kind must be high or low")

    if tolerance_atr < 0:
        raise ValueError("tolerance_atr cannot be negative")

    if min_touches < 2:
        raise ValueError("min_touches must be at least 2")

    if atr_values is None:
        atr_values = calculate_atr(candles)

    groups = []

    for swing in swings:
        atr = atr_values[swing.index]

        if atr is None or atr <= 0:
            continue

        matched_group = None

        for group in groups:
            group_level = sum(
                item.price for item in group
            ) / len(group)

            group_atr_values = [
                atr_values[item.index]
                for item in group
                if atr_values[item.index] is not None
            ]

            reference_atr = (
                sum(group_atr_values) / len(group_atr_values)
                if group_atr_values
                else atr
            )

            tolerance = max(
                reference_atr * tolerance_atr,
                1e-10,
            )

            if abs(swing.price - group_level) <= tolerance:
                matched_group = group
                break

        if matched_group is None:
            groups.append([swing])
        else:
            matched_group.append(swing)

    pools = []

    for group in groups:
        if len(group) < min_touches:
            continue

        level = sum(item.price for item in group) / len(group)

        first_swing = min(group, key=lambda item: item.index)
        last_swing = max(group, key=lambda item: item.index)

        pools.append(
            LiquidityPool(
                kind=kind,
                level=level,
                touch_count=len(group),
                first_swing_timestamp_ms=first_swing.timestamp_ms,
                last_swing_timestamp_ms=last_swing.timestamp_ms,
                confirmation_index=last_swing.index + swing_right,
                swing_timestamps_ms=tuple(
                    item.timestamp_ms
                    for item in sorted(group, key=lambda item: item.index)
                ),
            )
        )

    return pools


# ============================================================
# FAIR VALUE GAPS
# ============================================================

def find_fair_value_gaps(candles, minimum_gap=0.0):
    """
    Three-candle imbalance detection.

    Bullish: current low > high two candles earlier.
    Bearish: current high < low two candles earlier.

    A gap is marked fully mitigated if a later candle trades
    through the entire original gap.
    """

    if minimum_gap < 0:
        raise ValueError("minimum_gap cannot be negative")

    gaps = []

    for i in range(2, len(candles)):
        first = candles[i - 2]
        current = candles[i]

        bullish_gap = current.low - first.high

        if bullish_gap > minimum_gap:
            lower = first.high
            upper = current.low

            mitigation_time = None

            for later in candles[i + 1:]:
                if later.low <= lower:
                    mitigation_time = later.timestamp_ms
                    break

            gaps.append(
                FairValueGap(
                    timestamp_ms=current.timestamp_ms,
                    direction="bullish",
                    lower=lower,
                    upper=upper,
                    midpoint=(lower + upper) / 2,
                    mitigated=mitigation_time is not None,
                    mitigated_timestamp_ms=mitigation_time,
                )
            )

        bearish_gap = first.low - current.high

        if bearish_gap > minimum_gap:
            lower = current.high
            upper = first.low

            mitigation_time = None

            for later in candles[i + 1:]:
                if later.high >= upper:
                    mitigation_time = later.timestamp_ms
                    break

            gaps.append(
                FairValueGap(
                    timestamp_ms=current.timestamp_ms,
                    direction="bearish",
                    lower=lower,
                    upper=upper,
                    midpoint=(lower + upper) / 2,
                    mitigated=mitigation_time is not None,
                    mitigated_timestamp_ms=mitigation_time,
                )
            )

    return gaps


# ============================================================
# MARKET STRUCTURE ENGINE
# ============================================================

def analyze_market_structure(
    candles,
    timeframe,
    swing_left=2,
    swing_right=2,
    atr_period=14,
    displacement_atr=1.0,
    min_sweep_penetration_atr=0.05,
    min_sweep_reclaim_atr=0.05,
    liquidity_tolerance_atr=0.10,
    liquidity_min_touches=2,
):
    if timeframe not in TIMEFRAMES:
        raise ValueError(f"Unsupported timeframe: {timeframe}")

    _validate_candles(candles, timeframe)

    if not candles:
        return StructureResult(
            timeframe=timeframe,
            candle_count=0,
            bias="neutral",
            latest_swing_high=None,
            latest_swing_low=None,
            events=[],
            fair_value_gaps=[],
            displacement_count=0,
            liquidity_pools=[],
        )

    if atr_period < 1:
        raise ValueError("ATR period must be at least 1")

    if displacement_atr < 0:
        raise ValueError("displacement_atr cannot be negative")

    swing_highs, swing_lows = find_swings(
        candles,
        left=swing_left,
        right=swing_right,
    )

    highs_by_confirmation = {}
    lows_by_confirmation = {}

    for swing in swing_highs:
        confirmation_index = swing.index + swing_right
        highs_by_confirmation.setdefault(
            confirmation_index, []
        ).append(swing)

    for swing in swing_lows:
        confirmation_index = swing.index + swing_right
        lows_by_confirmation.setdefault(
            confirmation_index, []
        ).append(swing)

    atr_values = calculate_atr(candles, atr_period)

    high_pools = find_liquidity_pools(
        candles,
        swing_highs,
        "high",
        atr_values=atr_values,
        tolerance_atr=liquidity_tolerance_atr,
        min_touches=liquidity_min_touches,
        swing_right=swing_right,
    )

    low_pools = find_liquidity_pools(
        candles,
        swing_lows,
        "low",
        atr_values=atr_values,
        tolerance_atr=liquidity_tolerance_atr,
        min_touches=liquidity_min_touches,
        swing_right=swing_right,
    )

    liquidity_pools = high_pools + low_pools

    latest_high = None
    latest_low = None

    protected_high = None
    protected_low = None

    broken_highs = set()
    broken_lows = set()

    swept_highs = set()
    swept_lows = set()

    swept_high_pools = set()
    swept_low_pools = set()

    bias = "neutral"
    events = []
    displacement_count = 0

    for i, candle in enumerate(candles):

        # ----------------------------------------------------
        # 1. Make only confirmed pivots available.
        # ----------------------------------------------------

        for swing in highs_by_confirmation.get(i, []):
            latest_high = swing

            # In a bearish structure, a newly confirmed
            # lower high can become the protected high.
            if (
                bias == "bearish"
                and protected_high is not None
                and swing.price < protected_high.price
            ):
                protected_high = swing

        for swing in lows_by_confirmation.get(i, []):
            latest_low = swing

            # In a bullish structure, a newly confirmed
            # higher low can become the protected low.
            if (
                bias == "bullish"
                and protected_low is not None
                and swing.price > protected_low.price
            ):
                protected_low = swing

        # ----------------------------------------------------
        # 2. Use ATR from the previous candle.
        # ----------------------------------------------------

        atr = atr_values[i - 1] if i > 0 else None

        body = abs(candle.close - candle.open)

        is_displacement = (
            atr is not None
            and atr > 0
            and body >= atr * displacement_atr
        )

        if is_displacement:
            displacement_count += 1

        # ----------------------------------------------------
        # 3. High-side liquidity sweep.
        # ----------------------------------------------------

        if (
            latest_high is not None
            and latest_high.index not in broken_highs
            and latest_high.index not in swept_highs
            and atr is not None
            and atr > 0
            and candle.high > latest_high.price
            and candle.close < latest_high.price
        ):
            penetration_atr = (
                candle.high - latest_high.price
            ) / atr

            reclaim_atr = (
                latest_high.price - candle.close
            ) / atr

            # Mark the level processed even if the sweep
            # fails quality thresholds.
            swept_highs.add(latest_high.index)

            if (
                penetration_atr >= min_sweep_penetration_atr
                and reclaim_atr >= min_sweep_reclaim_atr
            ):
                if is_displacement and reclaim_atr >= 0.25:
                    quality = "strong"
                elif reclaim_atr >= 0.10:
                    quality = "moderate"
                else:
                    quality = "weak"

                events.append(
                    StructureEvent(
                        timestamp_ms=candle.timestamp_ms,
                        event="liquidity_sweep",
                        direction="bearish",
                        level=latest_high.price,
                        close=candle.close,
                        swing_timestamp_ms=latest_high.timestamp_ms,
                        displacement=is_displacement,
                        penetration_atr=penetration_atr,
                        reclaim_atr=reclaim_atr,
                        quality=quality,
                    )
                )

        # ----------------------------------------------------
        # 4. Low-side liquidity sweep.
        # ----------------------------------------------------

        if (
            latest_low is not None
            and latest_low.index not in broken_lows
            and latest_low.index not in swept_lows
            and atr is not None
            and atr > 0
            and candle.low < latest_low.price
            and candle.close > latest_low.price
        ):
            penetration_atr = (
                latest_low.price - candle.low
            ) / atr

            reclaim_atr = (
                candle.close - latest_low.price
            ) / atr

            swept_lows.add(latest_low.index)

            if (
                penetration_atr >= min_sweep_penetration_atr
                and reclaim_atr >= min_sweep_reclaim_atr
            ):
                if is_displacement and reclaim_atr >= 0.25:
                    quality = "strong"
                elif reclaim_atr >= 0.10:
                    quality = "moderate"
                else:
                    quality = "weak"

                events.append(
                    StructureEvent(
                        timestamp_ms=candle.timestamp_ms,
                        event="liquidity_sweep",
                        direction="bullish",
                        level=latest_low.price,
                        close=candle.close,
                        swing_timestamp_ms=latest_low.timestamp_ms,
                        displacement=is_displacement,
                        penetration_atr=penetration_atr,
                        reclaim_atr=reclaim_atr,
                        quality=quality,
                    )
                )

        # ----------------------------------------------------
        # 5. Sweep equal-high liquidity pools.
        # ----------------------------------------------------

        for pool_index, pool in enumerate(high_pools):
            if (
                pool_index in swept_high_pools
                or i < pool.confirmation_index
                or atr is None
                or atr <= 0
            ):
                continue

            if (
                candle.high > pool.level
                and candle.close < pool.level
            ):
                swept_high_pools.add(pool_index)

                penetration_atr = (
                    candle.high - pool.level
                ) / atr

                reclaim_atr = (
                    pool.level - candle.close
                ) / atr

                if (
                    penetration_atr >= min_sweep_penetration_atr
                    and reclaim_atr >= min_sweep_reclaim_atr
                ):
                    events.append(
                        StructureEvent(
                            timestamp_ms=candle.timestamp_ms,
                            event="liquidity_pool_sweep",
                            direction="bearish",
                            level=pool.level,
                            close=candle.close,
                            swing_timestamp_ms=pool.last_swing_timestamp_ms,
                            displacement=is_displacement,
                            penetration_atr=penetration_atr,
                            reclaim_atr=reclaim_atr,
                            quality=(
                                "strong"
                                if is_displacement and reclaim_atr >= 0.25
                                else "moderate"
                                if reclaim_atr >= 0.10
                                else "weak"
                            ),
                        )
                    )

        # ----------------------------------------------------
        # 6. Sweep equal-low liquidity pools.
        # ----------------------------------------------------

        for pool_index, pool in enumerate(low_pools):
            if (
                pool_index in swept_low_pools
                or i < pool.confirmation_index
                or atr is None
                or atr <= 0
            ):
                continue

            if (
                candle.low < pool.level
                and candle.close > pool.level
            ):
                swept_low_pools.add(pool_index)

                penetration_atr = (
                    pool.level - candle.low
                ) / atr

                reclaim_atr = (
                    candle.close - pool.level
                ) / atr

                if (
                    penetration_atr >= min_sweep_penetration_atr
                    and reclaim_atr >= min_sweep_reclaim_atr
                ):
                    events.append(
                        StructureEvent(
                            timestamp_ms=candle.timestamp_ms,
                            event="liquidity_pool_sweep",
                            direction="bullish",
                            level=pool.level,
                            close=candle.close,
                            swing_timestamp_ms=pool.last_swing_timestamp_ms,
                            displacement=is_displacement,
                            penetration_atr=penetration_atr,
                            reclaim_atr=reclaim_atr,
                            quality=(
                                "strong"
                                if is_displacement and reclaim_atr >= 0.25
                                else "moderate"
                                if reclaim_atr >= 0.10
                                else "weak"
                            ),
                        )
                    )

        # ----------------------------------------------------
        # 7. Structural breaks.
        # ----------------------------------------------------

        bullish_break = (
            latest_high is not None
            and latest_high.index not in broken_highs
            and candle.close > latest_high.price
        )

        bearish_break = (
            latest_low is not None
            and latest_low.index not in broken_lows
            and candle.close < latest_low.price
        )

        # ----------------------------------------------------
        # 8. Initial structural direction.
        # ----------------------------------------------------

        if bias == "neutral":

            if bullish_break and not bearish_break:
                events.append(
                    StructureEvent(
                        timestamp_ms=candle.timestamp_ms,
                        event="bos",
                        direction="bullish",
                        level=latest_high.price,
                        close=candle.close,
                        swing_timestamp_ms=latest_high.timestamp_ms,
                        displacement=is_displacement,
                    )
                )

                broken_highs.add(latest_high.index)
                protected_low = latest_low
                bias = "bullish"

            elif bearish_break and not bullish_break:
                events.append(
                    StructureEvent(
                        timestamp_ms=candle.timestamp_ms,
                        event="bos",
                        direction="bearish",
                        level=latest_low.price,
                        close=candle.close,
                        swing_timestamp_ms=latest_low.timestamp_ms,
                        displacement=is_displacement,
                    )
                )

                broken_lows.add(latest_low.index)
                protected_high = latest_high
                bias = "bearish"

        # ----------------------------------------------------
        # 9. Bullish structural direction.
        # ----------------------------------------------------

        elif bias == "bullish":

            # Protected low break produces bearish MSS.
            if (
                protected_low is not None
                and protected_low.index not in broken_lows
                and candle.close < protected_low.price
            ):
                events.append(
                    StructureEvent(
                        timestamp_ms=candle.timestamp_ms,
                        event="mss",
                        direction="bearish",
                        level=protected_low.price,
                        close=candle.close,
                        swing_timestamp_ms=protected_low.timestamp_ms,
                        displacement=is_displacement,
                    )
                )

                broken_lows.add(protected_low.index)
                protected_high = latest_high
                protected_low = None
                bias = "bearish"

            elif bullish_break:
                events.append(
                    StructureEvent(
                        timestamp_ms=candle.timestamp_ms,
                        event="bos",
                        direction="bullish",
                        level=latest_high.price,
                        close=candle.close,
                        swing_timestamp_ms=latest_high.timestamp_ms,
                        displacement=is_displacement,
                    )
                )

                broken_highs.add(latest_high.index)

        # ----------------------------------------------------
        # 10. Bearish structural direction.
        # ----------------------------------------------------

        elif bias == "bearish":

            # Protected high break produces bullish MSS.
            if (
                protected_high is not None
                and protected_high.index not in broken_highs
                and candle.close > protected_high.price
            ):
                events.append(
                    StructureEvent(
                        timestamp_ms=candle.timestamp_ms,
                        event="mss",
                        direction="bullish",
                        level=protected_high.price,
                        close=candle.close,
                        swing_timestamp_ms=protected_high.timestamp_ms,
                        displacement=is_displacement,
                    )
                )

                broken_highs.add(protected_high.index)
                protected_low = latest_low
                protected_high = None
                bias = "bullish"

            elif bearish_break:
                events.append(
                    StructureEvent(
                        timestamp_ms=candle.timestamp_ms,
                        event="bos",
                        direction="bearish",
                        level=latest_low.price,
                        close=candle.close,
                        swing_timestamp_ms=latest_low.timestamp_ms,
                        displacement=is_displacement,
                    )
                )

                broken_lows.add(latest_low.index)

    # --------------------------------------------------------
    # 11. Fair Value Gaps.
    # --------------------------------------------------------

    gaps = find_fair_value_gaps(candles)

    return StructureResult(
        timeframe=timeframe,
        candle_count=len(candles),
        bias=bias,
        latest_swing_high=(
            latest_high.price if latest_high else None
        ),
        latest_swing_low=(
            latest_low.price if latest_low else None
        ),
        events=events,
        fair_value_gaps=gaps,
        displacement_count=displacement_count,
        liquidity_pools=liquidity_pools,
    )


# ============================================================
# MULTI-TIMEFRAME HISTORICAL ANALYSIS
# ============================================================

def analyze_all_timeframes(db_path=DEFAULT_DATABASE):
    results = {}

    for timeframe in ("H4", "H1", "M15", "M5"):
        candles = load_candles(
            timeframe,
            db_path=db_path,
            completed_only=True,
        )

        results[timeframe] = analyze_market_structure(
            candles,
            timeframe,
        )

    return results


# ============================================================
# REPORTING
# ============================================================

def print_report(results):
    print("\nMARKET STRUCTURE REPORT")
    print("=" * 55)

    for timeframe, result in results.items():

        bos_count = sum(
            event.event == "bos"
            for event in result.events
        )

        mss_count = sum(
            event.event == "mss"
            for event in result.events
        )

        sweep_count = sum(
            event.event == "liquidity_sweep"
            for event in result.events
        )

        pool_sweep_count = sum(
            event.event == "liquidity_pool_sweep"
            for event in result.events
        )

        bullish_gaps = sum(
            gap.direction == "bullish"
            for gap in result.fair_value_gaps
        )

        bearish_gaps = sum(
            gap.direction == "bearish"
            for gap in result.fair_value_gaps
        )

        mitigated_gaps = sum(
            gap.mitigated
            for gap in result.fair_value_gaps
        )

        print(f"\n{timeframe}")
        print("-" * 35)
        print(f"Completed candles: {result.candle_count}")
        print(f"Directional bias: {result.bias}")
        print(f"Latest swing high: {result.latest_swing_high}")
        print(f"Latest swing low: {result.latest_swing_low}")
        print(f"BOS events: {bos_count}")
        print(f"MSS events: {mss_count}")
        print(f"Liquidity sweeps: {sweep_count}")
        print(f"Liquidity pool sweeps: {pool_sweep_count}")
        print(f"Liquidity pools: {len(result.liquidity_pools)}")
        print(f"Bullish FVGs: {bullish_gaps}")
        print(f"Bearish FVGs: {bearish_gaps}")
        print(f"Fully mitigated FVGs: {mitigated_gaps}")
        print(f"Displacement candles: {result.displacement_count}")

        print("\nRecent events:")

        for event in result.events[-5:]:
            print(
                f"{event.event} | {event.direction} | "
                f"level={event.level:.5f} | "
                f"displacement={event.displacement} | "
                f"quality={event.quality} | "
                f"penetration={event.penetration_atr} ATR | "
                f"reclaim={event.reclaim_atr} ATR"
            )


if __name__ == "__main__":
    results = analyze_all_timeframes()
    print_report(results)