from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import floor
from typing import Optional
from .strategies.base import PIP_SIZE, SignalPlan


@dataclass(frozen=True)
class PropTradeTicket:
    plan: SignalPlan
    lots: float
    planned_risk_usd: float
    be_trigger_price: float
    be_stop_price: float
    expires_at_utc: datetime
    max_chase_price: float


def build_prop_ticket(
    plan: SignalPlan,
    risk_usd: float = 5.0,
    spread_cushion_pips: float = 1.0,
    pip_value_per_lot: float = 10.0,
    lot_step: float = 0.01,
    min_lot: float = 0.01,
    max_lot: float = 1.25,
    now_utc: Optional[datetime] = None,
) -> Optional[PropTradeTicket]:
    """Calculate MT5 lot size, BE trigger, and expiry for Alpha Direct ($2,500)."""
    effective_pips = plan.risk_pips + spread_cushion_pips
    risk_per_lot = effective_pips * pip_value_per_lot
    if risk_per_lot <= 0:
        return None

    raw_lots = risk_usd / risk_per_lot
    lots = floor((raw_lots + 1e-12) / lot_step) * lot_step
    lots = min(lots, max_lot)
    if lots < min_lot:
        return None

    planned_risk = round(lots * risk_per_lot, 2)
    risk_px = abs(plan.entry_ref - plan.stop_loss)
    be_pad = 0.5 * PIP_SIZE
    chase_pad = 2.0 * PIP_SIZE

    if plan.direction == "bullish":
        be_trigger = plan.entry_ref + risk_px
        be_stop = plan.entry_ref + be_pad
        max_chase = plan.entry_ref + chase_pad
    else:
        be_trigger = plan.entry_ref - risk_px
        be_stop = plan.entry_ref - be_pad
        max_chase = plan.entry_ref - chase_pad

    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return PropTradeTicket(
        plan=plan,
        lots=round(lots, 2),
        planned_risk_usd=planned_risk,
        be_trigger_price=round(be_trigger, 5),
        be_stop_price=round(be_stop, 5),
        expires_at_utc=now + timedelta(minutes=15),
        max_chase_price=round(max_chase, 5),
    )


def get_daily_counts(store, now_utc: Optional[datetime] = None) -> tuple[int, int]:
    day_key = (now_utc or datetime.now(timezone.utc)).strftime("%Y-%m-%d")
    wins = int(store.get_state(f"wins_{day_key}", "0") or 0)
    losses = int(store.get_state(f"losses_{day_key}", "0") or 0)
    return wins, losses


def record_daily_outcome(store, outcome: str, now_utc: Optional[datetime] = None) -> tuple[int, int]:
    day_key = (now_utc or datetime.now(timezone.utc)).strftime("%Y-%m-%d")
    wins, losses = get_daily_counts(store, now_utc)
    if outcome == "win":
        wins += 1
        store.set_state(f"wins_{day_key}", str(wins))
    elif outcome == "loss":
        losses += 1
        store.set_state(f"losses_{day_key}", str(losses))
    return wins, losses


def is_daily_cap_reached(
    store,
    max_wins: int = 1,
    max_losses: int = 2,
    now_utc: Optional[datetime] = None,
) -> tuple[bool, str]:
    wins, losses = get_daily_counts(store, now_utc)
    if wins >= max_wins:
        return True, f"Daily win cap reached ({wins}/{max_wins}) — protecting 15% consistency rule."
    if losses >= max_losses:
        return True, f"Daily loss cap reached ({losses}/{max_losses}) — protecting daily drawdown."
    return False, "OK"