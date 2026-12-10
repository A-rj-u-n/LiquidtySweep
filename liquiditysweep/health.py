
from dataclasses import dataclass
from datetime import datetime
from typing import Dict

from .providers.models import Quote, Candle
from .quality import (
    assess_quote,
    assess_candles,
    assess_candle_series,
)


REQUIRED_TIMEFRAMES = ("M5", "M15", "H1", "H4")


@dataclass(frozen=True)
class HealthReport:
    data_healthy: bool
    analysis_ready: bool
    execution_ready: bool
    quote_age_seconds: float
    timeframe_results: Dict[str, dict]
    blockers: tuple
    warnings: tuple


def assess_system_health(
    quote: Quote,
    candles_by_timeframe: Dict[str, list[Candle]],
    now: datetime = None,
) -> HealthReport:

    blockers = []
    warnings = []
    timeframe_results = {}

    # 1. Assess reference quote
    quote_quality = assess_quote(
        quote,
        now=now,
    )

    if not quote_quality.valid:
        blockers.append("Quote data is invalid.")

    if not quote_quality.fresh:
        blockers.append("Reference quote is stale.")

    if not quote_quality.execution_ready:
        warnings.append(
            "Broker-specific bid/ask is unavailable."
        )

    # 2. Assess each required timeframe
    all_candles_healthy = True

    for timeframe in REQUIRED_TIMEFRAMES:
        candles = candles_by_timeframe.get(timeframe, [])

        if not candles:
            timeframe_results[timeframe] = {
                "valid": False,
                "complete": False,
                "fresh": False,
                "stale": True,
                "missing": 0,
                "duplicates": 0,
                "forming": 0,
                "reasons": ("No candles received.",),
            }

            blockers.append(
                f"{timeframe}: no candle data received."
            )
            all_candles_healthy = False
            continue

        structural = assess_candles(
            candles,
            now=now,
        )

        series = assess_candle_series(
            candles,
            now=now,
        )

        timeframe_results[timeframe] = {
            "valid": structural.valid and series.valid,
            "complete": structural.complete,
            "fresh": series.fresh,
            "stale": series.stale,
            "missing": len(series.missing_timestamps),
            "duplicates": len(structural.duplicate_timestamps),
            "forming": len(structural.incomplete_timestamps),
            "reasons": (
                structural.reasons + series.reasons
            ),
        }

        timeframe_healthy = (
            structural.valid
            and series.valid
            and series.fresh
            and not series.stale
        )

        if not timeframe_healthy:
            all_candles_healthy = False
            blockers.append(
                f"{timeframe}: candle quality requirements failed."
            )

        if not structural.complete:
            warnings.append(
                f"{timeframe}: forming or incomplete candles exist."
            )

    # 3. Determine readiness levels
    data_healthy = (
        quote_quality.valid
        and quote_quality.fresh
        and all_candles_healthy
    )

    analysis_ready = data_healthy

    execution_ready = (
        data_healthy
        and quote_quality.execution_ready
    )

    return HealthReport(
        data_healthy=data_healthy,
        analysis_ready=analysis_ready,
        execution_ready=execution_ready,
        quote_age_seconds=quote_quality.age_seconds,
        timeframe_results=timeframe_results,
        blockers=tuple(blockers),
        warnings=tuple(warnings),
    )
