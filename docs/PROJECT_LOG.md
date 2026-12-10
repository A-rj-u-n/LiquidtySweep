### Stage 1 Results (2026-12-10 — 12-Month MT5 Demo History: H1=6,208, M15=24,826, M5=74,444)
| Strategy | DEV (70%) | OOS (30%) | Combined Net ($5 risk) | Worst MaxDD | Decision |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `trend_pullback` | 204t, -0.092R (-$93.85) | 77t, +0.037R (+$14.29) | -$79.56 (-0.057R) | $114.66 | **SCRAPPED** |
| `asian_range_fakeout` | 45t, +0.086R (+$19.39) | 14t, +0.394R (+$27.60) | +$46.99 (+0.159R) | $36.57 | **KEPT (Primary)** |
| `session_liquidity_sweep` | 6t, +0.139R (+$4.16) | 4t, +0.786R (+$15.72) | +$19.88 (+0.398R) | $1.31 | **REFINE (Secondary — increase sample size)** |

### Key Diagnostic Note
- `backtest.py` currently counts only full 2.0R TP hits in `Win%`, omitting profitable 4-hour `TIME` exits. Next iteration will separate `TP / SL / TIME+ / TIME-` and test 6h–8h holds + 1.5R/2.0R targets.

### Stage 1.6 Multi-Pair & Profit-Lock Results (2026-12-10 — 12-Month MT5 Demo, $5 Risk)
- **Removed:** `trend_pullback.py` deleted from `ALL_STRATEGIES`.
- **EUR/USD + GBP/USD Portfolio (`BE` at +1.0R):** 191 trades, +$100.12 (+0.105R), MaxDD $45.00.
- **EUR/USD Alone (`BE` at +1.0R):** 97 trades (8.1/mo), **+$105.86 (+0.218R)**, MaxDD **$35.00** (Net/DD **3.02x**).
- **EUR/USD Alone (`STEPPED` +1.0R->BE, +1.5R->+1.0R):** 97 trades, +$80.35 (+0.166R), MaxDD $40.09 (cut 7 full 2.0R winners in DEV).
- **Decision:** Drop GBP/USD from the shared account (lower EV stole slots from EUR/USD). Lock in **EUR/USD only** with `asian_range_fakeout` + `session_liquidity_sweep`, 2.0R target, and **BE at +1.0R**. Proceed to Stage 2 live bot refactor.

## Stage 2 — Live Bot Refactor & Alpha Direct Safeguards (2026-12-10)

### Added
- `liquiditysweep/news_filter.py` — Forex Factory JSON calendar cache with ±30m blackout and 90m warnings for High-Impact USD/EUR news.
- `liquiditysweep/prop_guard.py` — Automated MT5 lot sizing ($5 risk + 1p spread cushion), +1.0R BE trigger/stop math, 15m expiry, and daily cap (1W / 2L).
- `liquiditysweep/charting.py` — Dark-theme 60-candle M15 `matplotlib` PNG snapshots with Entry/SL/BE/TP overlays.

### Modified
- `liquiditysweep/storage.py` — Added `UNIQUE` candle index (`INSERT OR IGNORE`) to eliminate DB bloat; added `record_prop_signal`, `log_manual_outcome`, `get_journal_stats`.
- `liquiditysweep/telegram_bot.py` — Added `send_photo` and private journaling commands (`/win`, `/loss`, `/be`, `/skip`, `/news`, `/stats`).
- `liquiditysweep/live_analysis.py` — Replaced legacy `setup_engine` with `ALL_STRATEGIES` (`asian_range_fakeout` + `session_liquidity_sweep`) + smart bar-close caching (~100 Twelve Data calls/day).
- `main.py` — Removed duplicate `provider-status` block and added unified `python main.py run` launcher.

---

## Stage 1 — Modular Strategy Engine & 12-Month MT5 Backtest (2026-12-10)
- **Data:** Pulled 12 months of completed EUR/USD candles from independent MT5 demo (`data/mt5_history.db`: H1=6,208, M15=24,826, M5=74,444) normalized to true UTC.
- **Architecture:** Built pluggable `liquiditysweep/strategies/` interface (`base.py`, `trend_pullback.py`, `asian_range.py`, `liquidity_sweep.py`) and walk-forward `backtest.py` enforcing Alpha Direct $2,500 limits ($5 risk, $75 daily DD, $125 trailing DD locking at $2,500, 1 win or 2 losses/day).
- **Baseline Results (4h hold, 2.0R):**
  - `trend_pullback`: DEV 204t (-0.092R, -$93.85, MaxDD $114.66), OOS 77t (+0.037R, +$14.29) -> **-$79.56**
  - `asian_range_fakeout`: DEV 45t (+0.086R, +$19.39, MaxDD $36.57), OOS 14t (+0.394R, +$27.60) -> **+$46.99**
  - `session_liquidity_sweep` v1: DEV 6t (+0.139R, +$4.16), OOS 4t (+0.786R, +$15.72) -> **+$19.88**

## Stage 1.5 & 1.6 — Hold Window, Exit Rules & Multi-Pair Validation (2026-12-10)
- **Upgrades:** Extended max intraday hold from 4h to **8h**; expanded `session_liquidity_sweep` v2 to include Asian H/L and London H/L sweeps alongside PDH/PDL; removed `trend_pullback.py` after it breached the $125 trailing DD in DEV (-$117.63, MaxDD $145.16).
- **R:R & Exit Lock Comparison on EUR/USD (8h hold, $5 risk):**
  - **2.0R Set-and-Forget (`none`):** 95 trades, **+$151.28 (+0.318R)**, PF 1.57 DEV / 1.96 OOS, MaxDD **$35.00** (Net/DD **4.32x**).
  - **2.0R Breakeven at +1.0R (`be`):** 97 trades, +$105.86 (+0.218R), PF 1.46 DEV / 1.68 OOS, MaxDD $35.00 (gave back $45.42 without reducing MaxDD).
  - **2.0R Stepped Lock (`stepped`):** 97 trades, +$80.35 (+0.166R), MaxDD $40.09.
  - **1.5R Set-and-Forget:** Underperformed 2.0R across both strategies (+$105.80 combined vs. +$154.53).
- **Multi-Pair Portfolio Tests (Shared $2,500 Account):**
  - `GBPUSD` (`be`): 141t, +$87.10 (+0.124R); combined EU+GU dropped net to +$100.12 (MaxDD $45.00). **Scrapped.**
  - `USDJPY` (`none`): 58t, -$30.55 (-0.105R, MaxDD $58.80); combined EU+UJ dropped net to +$97.30. **Scrapped.**
  - `AUDUSD` (`none`): 66t, -$7.15 (-0.022R, MaxDD $52.76); combined EU+AU dropped net to +$134.65. **Scrapped.**

## Stage 2 & 3 — Live Bot Refactor & Production Lock (2026-12-10)
- **Added:**
  - `liquiditysweep/news_filter.py` — Forex Factory JSON cache with ±30m blackout and 90m warnings for High-Impact USD/EUR news.
  - `liquiditysweep/prop_guard.py` — Automated MT5 lot sizing ($5 risk + 1p spread cushion), 15m expiry, and daily cap (1W / 2L).
  - `liquiditysweep/charting.py` — Dark-theme 60-candle M15 `matplotlib` PNG snapshots with Entry, SL, and TP (2R) lines.
- **Modified:**
  - `liquiditysweep/storage.py` — Deduplicated historical candles via `UNIQUE` index (`INSERT OR IGNORE`) and added manual trade journal methods.
  - `liquiditysweep/telegram_bot.py` — Added `send_photo` and private journaling commands (`/win`, `/loss`, `/be`, `/skip`, `/news`, `/stats`).
  - `liquiditysweep/live_analysis.py` & `main.py` — Smart bar-close caching (~100 Twelve Data calls/day) and unified `python main.py run` service.
- **Locked Production Setup:** **EUR/USD only**, `asian_range_fakeout` + `session_liquidity_sweep`, **Set-and-Forget 2.0R** (no BE move), **8-hour max intraday hold**, $5 initial risk.