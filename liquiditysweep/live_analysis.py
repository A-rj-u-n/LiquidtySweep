"""Live, read-only EUR/USD market analysis, strategy evaluation, and Telegram alerting."""
from __future__ import annotations
import json
import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .charting import render_signal_chart
from .market_sessions import get_market_session
from .market_structure import CandleBar
from .news_filter import check_news_blackout
from .prop_guard import PropTradeTicket, build_prop_ticket, is_daily_cap_reached
from .providers.twelve_data import TwelveDataProvider
from .strategies import ALL_STRATEGIES
from .strategies.base import in_active_session

TF_SECONDS = {"M5": 300, "M15": 900, "H1": 3600}


@dataclass(frozen=True)
class LiveAnalysisReport:
    analysed_at_utc: datetime
    symbol: str
    market_status: str
    session: str
    decision: str
    reason: str
    ticket: Optional[PropTradeTicket]
    signal_id: Optional[str]
    chart_path: Optional[Path]
    alert_sent: bool
    warnings: tuple[str, ...]


def _to_completed_bars(candles, tf: str, now_utc: datetime) -> list[CandleBar]:
    dur = TF_SECONDS[tf]
    now_ts = now_utc.timestamp()
    bars = []
    for c in sorted(candles, key=lambda x: x.candle_time_utc):
        open_ts = c.candle_time_utc.astimezone(timezone.utc).timestamp()
        if open_ts + dur <= now_ts:
            bars.append(CandleBar(
                timestamp_ms=int(open_ts * 1000),
                open=c.open, high=c.high, low=c.low, close=c.close,
            ))
    return bars


def _signal_id(plan) -> str:
    raw = f"{plan.strategy}|{plan.direction}|{plan.timestamp_ms}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def format_setup_message(report: LiveAnalysisReport) -> str:
    ist_now = report.analysed_at_utc + timedelta(hours=5, minutes=30)
    t = report.ticket
    if t is None:
        lines = [
            f"LiquiditySweep | {report.symbol} ({ist_now:%H:%M} IST)",
            f"Status: {report.market_status} | Session: {report.session}",
            f"Decision: {report.decision}",
            f"Reason: {report.reason}",
        ]
    else:
        p = t.plan
        exp_ist = t.expires_at_utc + timedelta(hours=5, minutes=30)
        lines = [
            f"SETUP ALERT: {p.direction.upper()} {report.symbol}",
            f"Strategy: {p.strategy} | {p.reason}",
            f"Entry Ref: {p.entry_ref:.5f} (Max chase: {t.max_chase_price:.5f})",
            f"Stop Loss: {p.stop_loss:.5f} ({p.risk_pips:.1f} pips)",
            f"Take Profit (2R): {p.take_profit:.5f}",
            f"MT5 Volume: {t.lots:.2f} lots (~${t.planned_risk_usd:.2f} risk incl. 1p spread)",
            f"Expires: {exp_ist:%H:%M} IST | Set-and-Forget 2R (close if still open after 8h).",
        ]
        
    if report.warnings:
        lines.append("Warnings: " + " | ".join(report.warnings[:3]))
    return "\n".join(lines)


class LiveAnalysisService:
    def __init__(self, provider: TwelveDataProvider, store, symbol: str = "EUR/USD", telegram_bot=None, risk_usd: float = 5.0):
        self.provider = provider
        self.store = store
        self.symbol = symbol
        self.telegram_bot = telegram_bot
        self.risk_usd = risk_usd
        self._cache: dict[str, tuple[int, list]] = {}  # tf -> (last_bar_bucket, candles)

    def _get_cached_candles(self, tf: str, limit: int, now_utc: datetime, force: bool = False):
        dur = TF_SECONDS[tf]
        bucket = int(now_utc.timestamp()) // dur
        if not force and tf in self._cache and self._cache[tf][0] == bucket:
            return self._cache[tf][1]
        candles = self.provider.get_candles(self.symbol, tf, limit)
        self.store.save_candles(candles)

        # Only lock the cache for this bucket if the bar that just closed is actually present
        expected_open_ts = (bucket - 1) * dur
        now_ts = now_utc.timestamp()
        has_fresh_close = any(
            int(c.candle_time_utc.astimezone(timezone.utc).timestamp()) >= expected_open_ts
            and (c.candle_time_utc.astimezone(timezone.utc).timestamp() + dur) <= now_ts
            for c in candles
        )
        if has_fresh_close:
            self._cache[tf] = (bucket, candles)
        return candles

    def check_active_trade_reminders(self, now_utc: Optional[datetime] = None) -> None:
        """Runs every cycle (even outside entry sessions) to alert on 8h hold expiry & red-folder news."""
        active_raw = self.store.get_state("active_trade", "")
        if not active_raw or self.telegram_bot is None:
            return
        try:
            active = json.loads(active_raw)
        except json.JSONDecodeError:
            return

        now = now_utc or datetime.now(timezone.utc)
        changed = False

        # 1. 8-hour intraday close reminder
        close_due = datetime.fromisoformat(active["close_due_at_utc"])
        if not active.get("reminded_8h") and now >= close_due:
            opened_ist = datetime.fromisoformat(active["opened_at_utc"]) + timedelta(hours=5, minutes=30)
            self.telegram_bot.send_message(
                f"8-HOUR CLOSE REMINDER: Your {active['direction']} {self.symbol} trade "
                f"(opened {opened_ist:%H:%M} IST) has reached the 8h intraday limit. "
                f"Close manually on MT5 if still open, then log /win, /loss, or /be."
            )
            active["reminded_8h"] = True
            changed = True

        # 2. High-impact news blackout warning (fires ~30m prior, well ahead of Alpha Direct's +-5m window)
        news = check_news_blackout(now_utc=now)
        warned = set(active.get("warned_news", []))
        if news.blocked and news.reason not in warned:
            self.telegram_bot.send_message(
                f"ACTIVE TRADE NEWS WARNING: {news.reason}\n"
                f"Alpha Direct restricts opening/closing (including SL/TP fills) within +-5 min of high-impact news. "
                f"Review your open MT5 position before the window starts."
            )
            warned.add(news.reason)
            active["warned_news"] = sorted(warned)
            changed = True

        if changed:
            self.store.set_state("active_trade", json.dumps(active))

    def analyse_once(self, force_fetch: bool = False) -> LiveAnalysisReport:
        now = datetime.now(timezone.utc)
        sess = get_market_session(now=now)
        warnings: list[str] = []

        if not sess.is_open:
            return LiveAnalysisReport(now, self.symbol, sess.market_status, sess.session, "NO_TRADE", sess.reason, None, None, None, False, ())

        if self.store.get_state("active_trade", ""):
            return LiveAnalysisReport(
                now, self.symbol, sess.market_status, sess.session,
                "NO_TRADE", "Active trade open (/taken). Log /win, /loss, or /be to unlock scans.",
                None, None, None, False, (),
            )

        if not force_fetch and not in_active_session(int(now.timestamp() * 1000)):
            return LiveAnalysisReport(now, self.symbol, sess.market_status, sess.session, "NO_TRADE", "Outside active London/NY Overlap scan windows.", None, None, None, False, ())

        capped, cap_reason = is_daily_cap_reached(self.store, now_utc=now)
        if capped:
            return LiveAnalysisReport(now, self.symbol, sess.market_status, sess.session, "NO_TRADE", cap_reason, None, None, None, False, ())

        news = check_news_blackout(now_utc=now)
        warnings.extend(news.upcoming_warnings)
        if news.blocked:
            return LiveAnalysisReport(now, self.symbol, sess.market_status, sess.session, "NO_TRADE", news.reason, None, None, None, False, tuple(warnings))

        # Smart bar-close fetch (H1=80, M15=80, M5=45)
        h1_raw = self._get_cached_candles("H1", 80, now, force=force_fetch)
        m15_raw = self._get_cached_candles("M15", 80, now, force=force_fetch)
        m5_raw = self._get_cached_candles("M5", 45, now, force=force_fetch)

        h1 = _to_completed_bars(h1_raw, "H1", now)
        m15 = _to_completed_bars(m15_raw, "M15", now)
        m5 = _to_completed_bars(m5_raw, "M5", now)

        if len(h1) < 55 or len(m15) < 40 or len(m5) < 20:
            return LiveAnalysisReport(now, self.symbol, sess.market_status, sess.session, "NO_TRADE", "Insufficient completed candles.", None, None, None, False, tuple(warnings))

        plan = None
        for strat in ALL_STRATEGIES:
            candidate = strat.evaluate(h1, m15, m5)
            if candidate is not None:
                plan = candidate
                break

        if plan is None:
            return LiveAnalysisReport(now, self.symbol, sess.market_status, sess.session, "NO_TRADE", "No qualifying setup on latest closed bar.", None, None, None, False, tuple(warnings))

        ticket = build_prop_ticket(plan, risk_usd=self.risk_usd, now_utc=now)
        if ticket is None:
            return LiveAnalysisReport(now, self.symbol, sess.market_status, sess.session, "NO_TRADE", "Stop distance exceeds $5 min-lot risk budget.", None, None, None, False, tuple(warnings))

        sig_id = _signal_id(plan)
        self.store.record_prop_signal(sig_id, ticket, session_name=sess.session)
        saved = self.store.get_signal(sig_id)
        chart_path = render_signal_chart(m15, ticket, symbol=self.symbol)

        report = LiveAnalysisReport(
            now, self.symbol, sess.market_status, sess.session,
            "SETUP_CANDIDATE", plan.reason, ticket, sig_id, chart_path, False, tuple(warnings),
        )

        paused = self.store.get_state("paused", "false") == "true"
        alert_sent = False
        if saved and saved.get("telegram_sent_at_utc") is None and not paused and self.telegram_bot is not None:
            caption = format_setup_message(report)
            self.telegram_bot.send_photo(chart_path, caption=caption)
            self.store.mark_signal_telegram_sent(sig_id)
            alert_sent = True

        return LiveAnalysisReport(
            now, self.symbol, sess.market_status, sess.session,
            "SETUP_CANDIDATE", plan.reason, ticket, sig_id, chart_path, alert_sent, tuple(warnings),
        )

    def close(self):
        self.provider.close()