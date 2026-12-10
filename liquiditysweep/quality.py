
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import List
from zoneinfo import ZoneInfo

from .providers.models import Quote, Candle


TIMEFRAME_MINUTES = {
    "M1": 1,
    "M5": 5,
    "M15": 15,
    "M30": 30,
    "H1": 60,
    "H4": 240,
}


@dataclass(frozen=True)
class QuoteQuality:
    valid: bool
    fresh: bool
    execution_ready: bool
    age_seconds: float
    reasons: tuple


@dataclass(frozen=True)
class CandleQuality:
    valid: bool
    complete: bool
    duplicate_timestamps: tuple
    incomplete_timestamps: tuple
    reasons: tuple


def _utc_now(now=None):
    now = now or datetime.now(timezone.utc)

    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Current time must be timezone-aware.")

    return now.astimezone(timezone.utc)


def assess_quote(
    quote: Quote,
    max_age_seconds: int = 300,
    now=None,
) -> QuoteQuality:

    if max_age_seconds <= 0:
        raise ValueError("Maximum quote age must be positive.")

    current_time = _utc_now(now)
    observed = quote.observed_at_utc.astimezone(timezone.utc)

    age = (current_time - observed).total_seconds()
    reasons = []

    if age < -30:
        reasons.append("Quote timestamp is in the future.")

    if age > max_age_seconds:
        reasons.append("Quote is stale.")

    fresh = not reasons

    execution_ready = (
        fresh
        and quote.bid is not None
        and quote.ask is not None
    )

    if fresh and not execution_ready:
        reasons.append("Actual bid/ask is unavailable.")

    return QuoteQuality(
        valid=True,
        fresh=fresh,
        execution_ready=execution_ready,
        age_seconds=age,
        reasons=tuple(reasons),
    )


def assess_candles(
    candles: List[Candle],
    now=None,
) -> CandleQuality:

    current_time = _utc_now(now)
    reasons = []

    if not candles:
        return CandleQuality(
            valid=False,
            complete=False,
            duplicate_timestamps=(),
            incomplete_timestamps=(),
            reasons=("No candles received.",),
        )

    duplicates = []
    incomplete = []
    seen = set()

    for candle in candles:
        if candle.timeframe not in TIMEFRAME_MINUTES:
            reasons.append(
                f"Unsupported timeframe: {candle.timeframe}"
            )
            continue

        timestamp = candle.candle_time_utc.astimezone(timezone.utc)

        if timestamp in seen:
            duplicates.append(timestamp)
        else:
            seen.add(timestamp)

        duration = timedelta(
            minutes=TIMEFRAME_MINUTES[candle.timeframe]
        )

        expected_close = timestamp + duration

        if current_time < expected_close:
            incomplete.append(timestamp)

    if duplicates:
        reasons.append("Duplicate candle timestamps detected.")

    if incomplete:
        reasons.append("One or more candles are still forming.")

    unsupported = any(
        candle.timeframe not in TIMEFRAME_MINUTES
        for candle in candles
    )

    return CandleQuality(
        valid=not duplicates and not unsupported,
        complete=not incomplete and not unsupported,
        duplicate_timestamps=tuple(duplicates),
        incomplete_timestamps=tuple(incomplete),
        reasons=tuple(reasons),
    )


NEW_YORK = ZoneInfo("America/New_York")


def is_forex_market_open(timestamp: datetime) -> bool:
    """Check the standard Forex weekly schedule in New York time."""
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware.")

    local = timestamp.astimezone(NEW_YORK)
    weekday = local.weekday()
    market_close = datetime.strptime("17:00", "%H:%M").time()

    if weekday == 5:  # Saturday
        return False

    if weekday == 6:  # Sunday
        return local.time() >= market_close

    if weekday == 4:  # Friday
        return local.time() < market_close

    return True


@dataclass(frozen=True)
class CandleSeriesQuality:
    valid: bool
    market_open: bool
    fresh: bool
    stale: bool
    missing_timestamps: tuple
    latest_completed_at_utc: datetime | None
    age_seconds: float | None
    reasons: tuple


def assess_candle_series(
    candles: List[Candle],
    now=None,
    max_lag_bars: int = 2,
) -> CandleSeriesQuality:
    """Check candle gaps and freshness during expected Forex trading hours."""

    if max_lag_bars < 1:
        raise ValueError("max_lag_bars must be at least 1.")

    current_time = _utc_now(now)
    reasons = []

    if not candles:
        return CandleSeriesQuality(
            valid=False,
            market_open=is_forex_market_open(current_time),
            fresh=False,
            stale=True,
            missing_timestamps=(),
            latest_completed_at_utc=None,
            age_seconds=None,
            reasons=("No candles received.",),
        )

    timeframes = {c.timeframe for c in candles}

    if len(timeframes) != 1:
        raise ValueError("All candles must have the same timeframe.")

    timeframe = candles[0].timeframe

    if timeframe not in TIMEFRAME_MINUTES:
        raise ValueError(f"Unsupported timeframe: {timeframe}")

    interval = timedelta(minutes=TIMEFRAME_MINUTES[timeframe])

    ordered = sorted(
        candles,
        key=lambda candle: candle.candle_time_utc,
    )

    timestamps = [
        candle.candle_time_utc.astimezone(timezone.utc)
        for candle in ordered
    ]

    if len(set(timestamps)) != len(timestamps):
        reasons.append("Duplicate candle timestamps detected.")

    # Detect missing expected candle openings during market hours.
    missing = []

    unique_timestamps = sorted(set(timestamps))

    for previous, following in zip(
        unique_timestamps,
        unique_timestamps[1:],
    ):
        candidate = previous + interval

        while candidate < following:
            if is_forex_market_open(candidate):
                missing.append(candidate)

            candidate += interval

    if missing:
        reasons.append("Missing candles detected during expected trading hours.")

    # Find the most recent completed candle.
    completed = []

    for candle in ordered:
        opened = candle.candle_time_utc.astimezone(timezone.utc)
        closed = opened + interval

        if closed <= current_time:
            completed.append(closed)

    latest_completed = max(completed) if completed else None

    market_open = is_forex_market_open(current_time)
    age_seconds = None
    stale = False
    fresh = False

    if latest_completed is None:
        reasons.append("No completed candles are available.")

    elif market_open:
        age_seconds = (
            current_time - latest_completed
        ).total_seconds()

        stale = age_seconds > interval.total_seconds() * max_lag_bars
        fresh = not stale

        if stale:
            reasons.append("Latest completed candle is stale.")

    else:
        reasons.append(
            "Forex market is closed; live freshness is not evaluated."
        )

    valid = not missing and len(set(timestamps)) == len(timestamps)

    return CandleSeriesQuality(
        valid=valid,
        market_open=market_open,
        fresh=fresh,
        stale=stale,
        missing_timestamps=tuple(missing),
        latest_completed_at_utc=latest_completed,
        age_seconds=age_seconds,
        reasons=tuple(reasons),
    )
