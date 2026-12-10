
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Optional
from liquiditysweep.market_sessions import get_market_session
from liquiditysweep.providers.models import Candle
from liquiditysweep.market_structure import analyze_market_structure


REQUIRED_TIMEFRAMES = ("H4", "H1", "M15", "M5")

# Minimum completed candles needed for initial analysis.
MIN_CANDLES = 30

# Maximum permitted age of the latest completed candle.
# These include the candle duration plus a small provider-update grace period.
MAX_CANDLE_AGE_SECONDS = {
    "M5": 7 * 60,
    "M15": 20 * 60,
    "H1": 75 * 60,
    "H4": 255 * 60,
}

# Maximum age of the latest provider observation.
MAX_OBSERVATION_AGE_SECONDS = {
    "M5": 7 * 60,
    "M15": 20 * 60,
    "H1": 75 * 60,
    "H4": 255 * 60,
}

# Maximum permitted difference between latest completed candle close times.
MAX_TIMEFRAME_SKEW_SECONDS = (4 * 60 * 60) + (5 * 60)


@dataclass(frozen=True)
class TimeframeAssessment:
    timeframe: str
    candle_count: int
    bias: str
    events: tuple
    fair_value_gaps: tuple
    latest_candle_time: datetime


@dataclass(frozen=True)
class MarketAssessment:
    symbol: str
    analysed_at_utc: datetime
    overall_bias: str
    timeframes: dict[str, TimeframeAssessment]
    alignment: str
    decision: str
    warnings: tuple[str, ...]
    market_status: str = "UNKNOWN"
    trading_session: str = "UNKNOWN"
    analysed_at_ist: Optional[datetime] = None


def _validate_and_filter(
    candles: list[Candle],
    timeframe: str,
    now: datetime,
) -> list[SimpleNamespace]:

    if not candles:
        raise ValueError(f"No candles supplied for {timeframe}")

    expected_minutes = {
        "M5": 5,
        "M15": 15,
        "H1": 60,
        "H4": 240,
    }

    if timeframe not in expected_minutes:
        raise ValueError(f"Unsupported timeframe: {timeframe}")

    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Analysis time must be timezone-aware")

    duration_seconds = expected_minutes[timeframe] * 60
    now_utc = now.astimezone(timezone.utc)

    completed = []
    seen_timestamps = set()
    previous_timestamp = None
    data_sources = set()

    for candle in candles:

        if not isinstance(candle, Candle):
            raise TypeError(
                f"Expected Candle object in {timeframe}"
            )

        if candle.timeframe != timeframe:
            raise ValueError(
                f"Expected {timeframe}, received {candle.timeframe}"
            )

        timestamp = candle.candle_time_utc

        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError(
                f"Naive timestamp detected in {timeframe}: {timestamp}"
            )

        timestamp_utc = timestamp.astimezone(timezone.utc)

        if timestamp_utc in seen_timestamps:
            raise ValueError(
                f"Duplicate candle timestamp in {timeframe}: "
                f"{timestamp_utc}"
            )

        seen_timestamps.add(timestamp_utc)

        if (
            previous_timestamp is not None
            and timestamp_utc < previous_timestamp
        ):
            raise ValueError(
                f"Out-of-order candle timestamp in {timeframe}: "
                f"{timestamp_utc}"
            )

        previous_timestamp = timestamp_utc

        data_sources.add(candle.source)

        # Ignore candles that have not finished forming.
        candle_close_time = (
            timestamp_utc.timestamp() + duration_seconds
        )

        if candle_close_time > now_utc.timestamp():
            continue

        completed.append(candle)

    if len(data_sources) > 1:
        raise ValueError(
            f"Mixed data sources detected in {timeframe}: "
            f"{data_sources}"
        )

    if len(completed) < MIN_CANDLES:
        raise ValueError(
            f"{timeframe}: only {len(completed)} completed candles; "
            f"need at least {MIN_CANDLES}"
        )

    return [
        SimpleNamespace(
            timestamp_ms=int(
                c.candle_time_utc.astimezone(timezone.utc).timestamp()
                * 1000
            ),
            open=c.open,
            high=c.high,
            low=c.low,
            close=c.close,
        )
        for c in completed
    ]

def _find_candle_gaps(
    candles: list[Candle],
    timeframe: str,
    now: datetime,
) -> list[str]:

    expected_minutes = {
        "M5": 5,
        "M15": 15,
        "H1": 60,
        "H4": 240,
    }

    if timeframe not in expected_minutes:
        raise ValueError(f"Unsupported timeframe: {timeframe}")

    duration_seconds = expected_minutes[timeframe] * 60
    now_utc = now.astimezone(timezone.utc)

    completed = [
        candle
        for candle in candles
        if (
            candle.candle_time_utc.astimezone(timezone.utc).timestamp()
            + duration_seconds
        ) <= now_utc.timestamp()
    ]

    ordered = sorted(
        completed,
        key=lambda candle: candle.candle_time_utc,
    )

    warnings = []

    for previous, current in zip(ordered, ordered[1:]):
        elapsed = (
            current.candle_time_utc - previous.candle_time_utc
        ).total_seconds()

        if elapsed > duration_seconds:
            missing_intervals = int(
                elapsed // duration_seconds
            ) - 1

            warnings.append(
                f"{timeframe}: possible data gap of "
                f"{missing_intervals} candle intervals between "
                f"{previous.candle_time_utc.isoformat()} and "
                f"{current.candle_time_utc.isoformat()}. "
                "May be a scheduled market closure or missing data."
            )

    return warnings

def _validate_market_data_health(
    candles_by_timeframe: dict[str, list[Candle]],
    now: datetime,
    market_is_open: bool = True,
) -> list[str]:
    
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Analysis time must be timezone-aware")

    now_utc = now.astimezone(timezone.utc)

    latest_close_times = {}
    warnings = []

    duration_seconds = {
        "M5": 5 * 60,
        "M15": 15 * 60,
        "H1": 60 * 60,
        "H4": 240 * 60,
    }

    for timeframe in REQUIRED_TIMEFRAMES:

        candles = candles_by_timeframe[timeframe]

        if not candles:
            raise ValueError(
                f"No candles available for {timeframe}"
            )

        duration = duration_seconds[timeframe]

        completed = []

        for candle in candles:

            timestamp = candle.candle_time_utc

            if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                raise ValueError(
                    f"Naive candle timestamp in {timeframe}"
                )

            timestamp_utc = timestamp.astimezone(timezone.utc)

            close_time = (
                timestamp_utc.timestamp() + duration
            )

            if close_time <= now_utc.timestamp():
                completed.append(candle)

        if not completed:
            raise ValueError(
                f"No completed candles available for {timeframe}"
            )

        latest = max(
            completed,
            key=lambda candle: candle.candle_time_utc,
        )

        latest_open = latest.candle_time_utc.astimezone(timezone.utc)

        latest_close = (
            latest_open.timestamp() + duration
        )

        latest_close_datetime = datetime.fromtimestamp(
            latest_close,
            tz=timezone.utc,
        )

        latest_close_times[timeframe] = latest_close_datetime

        # 1. Check candle freshness.
        candle_age = (
            now_utc - latest_close_datetime
        ).total_seconds()

        max_candle_age = MAX_CANDLE_AGE_SECONDS[timeframe]

        if market_is_open and candle_age > max_candle_age:
            raise ValueError(
                f"Stale {timeframe} data: latest completed candle "
                f"closed {candle_age / 60:.1f} minutes ago. "
                f"Maximum permitted age is "
                f"{max_candle_age / 60:.1f} minutes."
            )

        # 2. Check how recently the provider data was observed.
        observed_at = latest.observed_at_utc

        if observed_at.tzinfo is None or observed_at.utcoffset() is None:
            raise ValueError(
                f"Naive observation timestamp in {timeframe}"
            )

        observed_at_utc = observed_at.astimezone(timezone.utc)

        observation_age = (
            now_utc - observed_at_utc
        ).total_seconds()

        if observation_age < 0:
            raise ValueError(
                f"Future observation timestamp detected in {timeframe}"
            )

        max_observation_age = (
            MAX_OBSERVATION_AGE_SECONDS[timeframe]
        )

        if market_is_open and observation_age > max_observation_age:
            raise ValueError(
                f"Stale provider observation in {timeframe}: "
                f"last observed {observation_age / 60:.1f} minutes ago."
            )

    # 3. Check synchronization between timeframes.
    earliest_close = min(latest_close_times.values())
    latest_close = max(latest_close_times.values())

    synchronization_skew = (
        latest_close - earliest_close
    ).total_seconds()

    if synchronization_skew > MAX_TIMEFRAME_SKEW_SECONDS:
        raise ValueError(
            "Timeframe synchronization failure: latest completed "
            f"candle close times differ by "
            f"{synchronization_skew / 60:.1f} minutes. "
            f"Maximum permitted difference is "
            f"{MAX_TIMEFRAME_SKEW_SECONDS / 60:.1f} minutes."
        )

    return warnings


def _analyse_timeframe(
    timeframe: str,
    candles: list[Candle],
    now: datetime,
) -> TimeframeAssessment:

    bars = _validate_and_filter(candles, timeframe, now)

    result = analyze_market_structure(bars, timeframe)

    duration_minutes = {
        "M5": 5,
        "M15": 15,
        "H1": 60,
        "H4": 240,
    }[timeframe]

    latest_time = max(
        candle.candle_time_utc
        for candle in candles
        if candle.candle_time_utc.timestamp()
        + duration_minutes * 60 <= now.timestamp()
    )

    return TimeframeAssessment(
        timeframe=timeframe,
        candle_count=len(bars),
        bias=str(result.bias),
        events=tuple(result.events),
        fair_value_gaps=tuple(result.fair_value_gaps),
        latest_candle_time=latest_time,
    )


def analyse_live_market(
    candles_by_timeframe: dict[str, list[Candle]],
    now: Optional[datetime] = None,
    closures: tuple[tuple[datetime, datetime], ...] = (),
) -> MarketAssessment:

    if now is None:
        now = datetime.now(timezone.utc)

    if now.tzinfo is None:
        raise ValueError("Analysis time must be timezone-aware")

    now = now.astimezone(timezone.utc)

    market_info = get_market_session(
        now=now,
        closures=closures,
    )

    missing = [
        timeframe
        for timeframe in REQUIRED_TIMEFRAMES
        if timeframe not in candles_by_timeframe
    ]

    if missing:
        raise ValueError(
            f"Missing required timeframes: {', '.join(missing)}"
        )

    symbols = {
        candle.symbol
        for timeframe in REQUIRED_TIMEFRAMES
        for candle in candles_by_timeframe[timeframe]
    }


    if len(symbols) != 1:
        raise ValueError(
            f"Expected one consistent symbol, received: {symbols}"
        )
    sources = {
        candle.source
        for timeframe in REQUIRED_TIMEFRAMES
        for candle in candles_by_timeframe[timeframe]
    }

    if len(sources) != 1:
        raise ValueError(
            f"Expected one consistent data source, received: {sources}"
        )

    # Validate freshness, observation age and synchronization
    # before performing market-structure analysis.
    health_warnings = _validate_market_data_health(
        candles_by_timeframe,
        now,
        market_is_open=market_info.is_open,
    )
    assessments = {}
    gap_warnings = []

    for timeframe in REQUIRED_TIMEFRAMES:

        assessments[timeframe] = _analyse_timeframe(
            timeframe,
            candles_by_timeframe[timeframe],
            now,
        )

        gap_warnings.extend(
            _find_candle_gaps(
                candles_by_timeframe[timeframe],
                timeframe,
                now,
            )
        )


    h4_bias = assessments["H4"].bias
    h1_bias = assessments["H1"].bias

    if h4_bias == h1_bias:
        overall_bias = h4_bias
    else:
        overall_bias = "neutral"

    m15_bias = assessments["M15"].bias
    m5_bias = assessments["M5"].bias

    if m15_bias == m5_bias == overall_bias and overall_bias != "neutral":
        alignment = "ALIGNED"
    else:
        alignment = "NOT ALIGNED"

    # Initial engine is analysis-only.
    # It deliberately does not issue executable trade signals.
    decision = "WAIT"

    warnings = (
        "Market structure is not itself a trade signal; the setup evaluator applies separate confluence and chronology gates.",
        "Candle OHLC data does not provide bid/ask execution prices.",
        "A directional bias is not a confirmed trading opportunity.",
        market_info.reason,
        *health_warnings,
        *gap_warnings,
    )

    return MarketAssessment(
        symbol=next(iter(symbols)),
        analysed_at_utc=now,
        overall_bias=overall_bias,
        timeframes=assessments,
        alignment=alignment,
        decision="WAIT",
        warnings=warnings,
        market_status=market_info.market_status,
        trading_session=market_info.session,
        analysed_at_ist=market_info.ist_now,
    )


def print_market_assessment(assessment: MarketAssessment) -> None:

    print("\n========== LIQUIDITYSWEEP INTELLIGENCE ==========")

    print(f"Symbol: {assessment.symbol}")
    print(f"Market status: {assessment.market_status}")
    print(f"Trading session: {assessment.trading_session}")

    if assessment.analysed_at_ist is not None:
        print(
            f"Analysis time (IST): "
            f"{assessment.analysed_at_ist.isoformat()}"
        )
    print(
        f"Analysis time (UTC): "
        f"{assessment.analysed_at_utc.isoformat()}"
    )

    print(f"Overall bias: {assessment.overall_bias}")
    print(f"Multi-timeframe alignment: {assessment.alignment}")
    print(f"Decision: {assessment.decision}")

    print("\n--- TIMEFRAME ANALYSIS ---")

    for timeframe in REQUIRED_TIMEFRAMES:
        item = assessment.timeframes[timeframe]

        print(f"\n{timeframe}")
        print(f"  Completed candles: {item.candle_count}")
        print(f"  Bias: {item.bias}")
        print(f"  Structure events: {len(item.events)}")
        print(f"  Fair value gaps: {len(item.fair_value_gaps)}")
        print(
            f"  Latest candle: "
            f"{item.latest_candle_time.isoformat()}"
        )

    print("\n--- WARNINGS ---")

    for warning in assessment.warnings:
        print(f"- {warning}")

    print("=================================================\n")
