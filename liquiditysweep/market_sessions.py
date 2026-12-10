from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable
from zoneinfo import ZoneInfo


UTC = timezone.utc

NEW_YORK = ZoneInfo("America/New_York")
LONDON = ZoneInfo("Europe/London")
TOKYO = ZoneInfo("Asia/Tokyo")
INDIA = ZoneInfo("Asia/Kolkata")


@dataclass(frozen=True)
class MarketSessionInfo:
    market_status: str
    session: str
    is_open: bool
    utc_now: datetime
    ist_now: datetime
    reason: str


def _validate_aware_datetime(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _inside_window(
    current_time,
    start_hour: int,
    end_hour: int,
) -> bool:
    return start_hour <= current_time.hour < end_hour


def _is_weekend_closure(now_utc: datetime) -> bool:
    """
    Standard retail FX weekly closure:
    Friday 17:00 New York until Sunday 17:00 New York.

    Uses New York local time so DST transitions are handled.
    """

    ny_time = now_utc.astimezone(NEW_YORK)
    weekday = ny_time.weekday()
    local_time = ny_time.time()

    # Saturday: closed all day.
    if weekday == 5:
        return True

    # Sunday: closed until 17:00 New York time.
    if weekday == 6 and local_time.hour < 17:
        return True

    # Friday: closed from 17:00 New York time.
    if weekday == 4 and (
        local_time.hour > 17
        or (local_time.hour == 17 and local_time.minute >= 0)
    ):
        return True

    return False


def _is_inside_scheduled_closure(
    now_utc: datetime,
    closures: Iterable[tuple[datetime, datetime]],
) -> bool:
    """
    Checks explicitly supplied closure windows.

    Each window must contain timezone-aware start and end datetimes.
    Windows are interpreted as [start, end).
    """

    for start, end in closures:
        _validate_aware_datetime(start, "Closure start")
        _validate_aware_datetime(end, "Closure end")

        start_utc = start.astimezone(UTC)
        end_utc = end.astimezone(UTC)

        if end_utc <= start_utc:
            raise ValueError(
                "Closure end must be later than closure start"
            )

        if start_utc <= now_utc < end_utc:
            return True

    return False


def _identify_session(now_utc: datetime) -> str:
    """
    Session windows use local exchange-centre time.

    Tokyo: 09:00–18:00
    London: 08:00–17:00
    New York: 08:00–17:00

    These are approximate market-session windows, not guarantees
    of liquidity or trading opportunity.
    """

    tokyo_time = now_utc.astimezone(TOKYO)
    london_time = now_utc.astimezone(LONDON)
    ny_time = now_utc.astimezone(NEW_YORK)

    tokyo_active = _inside_window(tokyo_time, 9, 18)
    london_active = _inside_window(london_time, 8, 17)
    ny_active = _inside_window(ny_time, 8, 17)

    if london_active and ny_active:
        return "LONDON_NEW_YORK_OVERLAP"

    if tokyo_active and london_active:
        return "ASIA_LONDON_OVERLAP"

    if london_active:
        return "LONDON"

    if ny_active:
        return "NEW_YORK"

    if tokyo_active:
        return "ASIAN"

    return "QUIET"


def get_market_session(
    now: datetime | None = None,
    closures: Iterable[tuple[datetime, datetime]] = (),
) -> MarketSessionInfo:
    
    """
    Returns the FX weekly market status and approximate active session.

    Optional closures can represent known holidays or early closures.
    Supply these from a trusted calendar source; they are not inferred.
    """

    if now is None:
        now = datetime.now(UTC)

    _validate_aware_datetime(now, "Analysis time")

    now_utc = now.astimezone(UTC)
    now_ist = now_utc.astimezone(INDIA)

    if _is_inside_scheduled_closure(now_utc, closures):
        return MarketSessionInfo(
            market_status="MARKET_CLOSED",
            session="SCHEDULED_CLOSURE",
            is_open=False,
            utc_now=now_utc,
            ist_now=now_ist,
            reason="Inside a configured holiday or early-close window.",
        )

    if _is_weekend_closure(now_utc):
        return MarketSessionInfo(
            market_status="MARKET_CLOSED",
            session="WEEKEND_CLOSED",
            is_open=False,
            utc_now=now_utc,
            ist_now=now_ist,
            reason="Forex market is in its standard weekly weekend closure.",
        )

    session = _identify_session(now_utc)

    return MarketSessionInfo(
        market_status="MARKET_OPEN",
        session=session,
        is_open=True,
        utc_now=now_utc,
        ist_now=now_ist,
        reason="Within the standard weekly forex trading window.",
    )