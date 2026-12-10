from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import matplotlib
matplotlib.use("Agg")  # Headless backend for Windows background execution
import matplotlib.pyplot as plt
from .prop_guard import PropTradeTicket

CHART_DIR = Path("data/charts")


def render_signal_chart(candles, ticket: PropTradeTicket, symbol: str = "EUR/USD") -> Path:
    """Render a 60-candle M15 snapshot with Entry, SL, TP, and BE (+1.0R) levels."""
    CHART_DIR.mkdir(parents=True, exist_ok=True)
    bars = candles[-60:]
    plan = ticket.plan

    fig, ax = plt.subplots(figsize=(10, 5.2), dpi=130)
    fig.patch.set_facecolor("#0f172a")
    ax.set_facecolor("#0f172a")

    for i, c in enumerate(bars):
        color = "#22c55e" if c.close >= c.open else "#ef4444"
        ax.plot([i, i], [c.low, c.high], color=color, linewidth=1.0)
        body_low = min(c.open, c.close)
        body_h = max(abs(c.close - c.open), 0.00002)
        ax.bar(i, body_h, bottom=body_low, width=0.62, color=color, edgecolor=color)

    # Horizontal trade levels
    ax.axhline(plan.entry_ref, color="#38bdf8", linestyle="-", linewidth=1.2, label=f"Entry: {plan.entry_ref:.5f}")
    ax.axhline(plan.stop_loss, color="#ef4444", linestyle="--", linewidth=1.2, label=f"SL: {plan.stop_loss:.5f} ({plan.risk_pips:.1f}p)")
    ax.axhline(plan.take_profit, color="#22c55e", linestyle="--", linewidth=1.3, label=f"TP (2R): {plan.take_profit:.5f}")

    dt = datetime.fromtimestamp(plan.timestamp_ms / 1000.0, tz=timezone.utc)
    ax.set_title(
        f"{symbol} M15 | {plan.strategy.upper()} | {plan.direction.upper()} | {ticket.lots:.2f} lots (~${ticket.planned_risk_usd:.2f} risk) | {dt:%Y-%m-%d %H:%M} UTC",
        color="#f8fafc", fontsize=10, fontweight="bold", pad=10,
    )
    ax.tick_params(colors="#94a3b8", labelsize=8)
    ax.grid(True, color="#1e293b", linestyle="--", linewidth=0.6)
    ax.legend(loc="upper left", facecolor="#1e293b", edgecolor="#334155", labelcolor="#f8fafc", fontsize=8)
    for spine in ax.spines.values():
        spine.set_color("#334155")

    out_path = CHART_DIR / f"{symbol.replace('/', '')}_{plan.strategy}_{plan.timestamp_ms}.png"
    plt.tight_layout()
    plt.savefig(out_path, facecolor=fig.get_facecolor())
    plt.close(fig)
    return out_path