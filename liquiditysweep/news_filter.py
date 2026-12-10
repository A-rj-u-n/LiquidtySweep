from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
import requests

FF_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
CACHE_PATH = Path("data/ff_calendar_cache.json")
CACHE_TTL_HOURS = 6
TARGET_CURRENCIES = {"USD", "EUR"}


@dataclass(frozen=True)
class NewsStatus:
    blocked: bool
    reason: str
    upcoming_warnings: tuple[str, ...]
    events_checked: int


def _load_events(force_refresh: bool = False) -> list[dict]:
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)

    if not force_refresh and CACHE_PATH.exists():
        age = datetime.now(timezone.utc) - datetime.fromtimestamp(
            CACHE_PATH.stat().st_mtime, tz=timezone.utc
        )
        if age < timedelta(hours=CACHE_TTL_HOURS):
            return json.loads(CACHE_PATH.read_text(encoding="utf-8"))

    resp = requests.get(FF_URL, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, list):
        raise RuntimeError("Unexpected Forex Factory calendar format.")
    CACHE_PATH.write_text(json.dumps(data), encoding="utf-8")
    return data


def check_news_blackout(
    now_utc: Optional[datetime] = None,
    block_minutes: int = 30,
    warn_minutes: int = 90,
) -> NewsStatus:
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    try:
        events = _load_events()
    except Exception as exc:
        # Fail-safe: warn rather than crash, but flag calendar unavailability
        return NewsStatus(
            blocked=False,
            reason=f"Calendar fetch unavailable ({type(exc).__name__}); verify Forex Factory manually.",
            upcoming_warnings=("News calendar could not be refreshed — check manually before entering.",),
            events_checked=0,
        )

    red_events = [
        e for e in events
        if str(e.get("country", "")).upper() in TARGET_CURRENCIES
        and str(e.get("impact", "")).lower() == "high"
    ]

    warnings: list[str] = []
    for ev in red_events:
        raw_date = ev.get("date")
        if not raw_date:
            continue
        try:
            ev_dt = datetime.fromisoformat(raw_date).astimezone(timezone.utc)
        except ValueError:
            continue

        diff_min = (ev_dt - now).total_seconds() / 60.0
        title = f"{ev.get('country')} {ev.get('title', 'High-Impact News')}"

        if -block_minutes <= diff_min <= block_minutes:
            return NewsStatus(
                blocked=True,
                reason=f"NEWS BLACKOUT: {title} at {ev_dt:%H:%M} UTC ({diff_min:+.0f} min).",
                upcoming_warnings=tuple(warnings),
                events_checked=len(red_events),
            )
        if block_minutes < diff_min <= warn_minutes:
            warnings.append(f"Upcoming in {diff_min:.0f}m: {title} ({ev_dt:%H:%M} UTC)")

    return NewsStatus(
        blocked=False,
        reason="No high-impact USD/EUR news within blackout window.",
        upcoming_warnings=tuple(warnings),
        events_checked=len(red_events),
    )


def format_upcoming_news(hours_ahead: int = 24) -> str:
    now = datetime.now(timezone.utc)
    try:
        events = _load_events()
    except Exception as exc:
        return f"Could not load Forex Factory calendar: {exc}"

    lines = [f"High-Impact USD/EUR News (next {hours_ahead}h):"]
    found = 0
    for ev in events:
        if str(ev.get("country", "")).upper() not in TARGET_CURRENCIES:
            continue
        if str(ev.get("impact", "")).lower() != "high":
            continue
        try:
            ev_dt = datetime.fromisoformat(ev["date"]).astimezone(timezone.utc)
        except Exception:
            continue
        diff_h = (ev_dt - now).total_seconds() / 3600.0
        if -0.5 <= diff_h <= hours_ahead:
            ist_dt = ev_dt + timedelta(hours=5, minutes=30)
            lines.append(f"- {ist_dt:%a %H:%M} IST ({ev_dt:%H:%M} UTC) | {ev['country']} | {ev.get('title')}")
            found += 1
    if found == 0:
        lines.append("None scheduled.")
    return "\n".join(lines)