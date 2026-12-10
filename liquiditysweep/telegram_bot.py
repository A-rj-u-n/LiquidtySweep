"""Private Telegram polling bot with chart snapshots and manual trade journaling. No order execution."""
from __future__ import annotations
import json
from datetime import datetime, timedelta, timezone
import time
from pathlib import Path
import requests
from .news_filter import format_upcoming_news
from .prop_guard import get_daily_counts, record_daily_outcome

def _parse_usd_arg(parts: list[str], default_value: float) -> float | None:
    if len(parts) < 2:
        return default_value
    cleaned = parts[1].replace("$", "").replace(",", "").replace("+", "").replace("-", "").strip()
    try:
        return abs(float(cleaned))
    except ValueError:
        return None
    
class TelegramBot:
    def __init__(self, token, allowed_user_id, store, poll_seconds=2, refresh_callback=None, risk_usd=5.0):
        if not token or not allowed_user_id:
            raise ValueError("Telegram token and TELEGRAM_ALLOWED_USER_ID are required.")
        if not str(allowed_user_id).isdigit():
            raise ValueError("TELEGRAM_ALLOWED_USER_ID must be a numeric Telegram user ID.")
        self.base = f"https://api.telegram.org/bot{token}"
        self.allowed_user_id = int(allowed_user_id)
        self.store = store
        self.poll_seconds = max(1.0, poll_seconds)
        self.offset = 0
        self.session = requests.Session()
        self.refresh_callback = refresh_callback
        self.risk_usd = float(risk_usd)

    def _call(self, method, payload=None, timeout=20):
        response = self.session.post(f"{self.base}/{method}", json=payload or {}, timeout=timeout)
        if response.status_code == 429:
            data = response.json().get("parameters", {})
            time.sleep(max(1, int(data.get("retry_after", 2))))
            raise RuntimeError("Telegram rate limit reached.")
        response.raise_for_status()
        data = response.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram API error: {data}")
        return data.get("result")

    def send_message(self, text: str):
        if len(text) > 4096:
            text = text[:4080] + "..."
        return self._call(
            "sendMessage",
            {"chat_id": self.allowed_user_id, "text": text, "disable_web_page_preview": True},
        )

    def send_photo(self, photo_path: Path, caption: str = ""):
        with open(photo_path, "rb") as img:
            response = self.session.post(
                f"{self.base}/sendPhoto",
                data={"chat_id": self.allowed_user_id, "caption": caption[:1024]},
                files={"photo": img},
                timeout=30,
            )
        response.raise_for_status()
        data = response.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram sendPhoto error: {data}")
        return data.get("result")

    def get_me(self):
        return self._call("getMe")

    def _handle(self, update):
        message = update.get("message") or update.get("edited_message")
        if not message:
            return
        sender = message.get("from", {}).get("id")
        chat = message.get("chat", {}).get("id")
        if sender != self.allowed_user_id or chat != self.allowed_user_id:
            return

        parts = (message.get("text") or "").strip().split()
        cmd = parts[0].lower() if parts else ""
        paused = self.store.get_state("paused", "false") == "true"

        if cmd in {"/start", "/help"}:
            reply = (
                "LiquiditySweep Intelligence (Read-Only Alert Bot)\n"
                "Commands:\n"
                "/status — bot, active trade & daily cap status\n"
                "/refresh — force one live scan\n"
                "/news — upcoming high-impact USD/EUR news\n"
                "/taken — lock new scans & start 8h close + news watch\n"
                "/win [usd] — log a win, unlock scans & update daily cap\n"
                "/loss [usd] — log a loss, unlock scans & update daily cap\n"
                "/be — log a breakeven trade & unlock scans\n"
                "/skip — mark latest alert skipped & unlock scans\n"
                "/stats — cumulative journal stats\n"
                "/pause | /resume — toggle alert delivery"
            )
        elif cmd == "/status":
            w, l = get_daily_counts(self.store)
            latest = self.store.get_latest_signal()
            latest_txt = (
                f"{latest['signal_type']} {latest['direction']} @ {latest['entry_reference']} ({latest['status']})"
                if latest else "None yet"
            )
            active_txt = "None"
            active_raw = self.store.get_state("active_trade", "")
            if active_raw:
                try:
                    act = json.loads(active_raw)
                    due_ist = datetime.fromisoformat(act["close_due_at_utc"]) + timedelta(hours=5, minutes=30)
                    active_txt = f"{act['direction']} (8h close @ {due_ist:%H:%M} IST)"
                except Exception:
                    active_txt = "Open"
            reply = (
                f"Status: ONLINE (Read-Only)\n"
                f"Alerts paused: {paused}\n"
                f"Active trade: {active_txt}\n"
                f"Today's cap: {w}/1 wins | {l}/2 losses\n"
                f"Latest signal: {latest_txt}"
            )
        elif cmd == "/taken":
            now_utc = datetime.now(timezone.utc)
            close_due = now_utc + timedelta(hours=8)
            due_ist = close_due + timedelta(hours=5, minutes=30)
            latest = self.store.get_latest_signal()
            active = {
                "signal_id": latest["signal_id"] if latest else "manual",
                "direction": latest["direction"].upper() if latest else "MANUAL",
                "entry_ref": latest["entry_reference"] if latest else 0.0,
                "opened_at_utc": now_utc.isoformat(),
                "close_due_at_utc": close_due.isoformat(),
                "reminded_8h": False,
                "warned_news": [],
            }
            self.store.set_state("active_trade", json.dumps(active))
            reply = (
                f"Active trade locked ({active['direction']}).\n"
                f"New entry alerts paused until you send /win, /loss, or /be.\n"
                f"8-hour close reminder set for {due_ist:%H:%M} IST + active news watch ON."
            )
        elif cmd == "/news":
            reply = format_upcoming_news(48)
        elif cmd == "/win":
            pnl = _parse_usd_arg(parts, self.risk_usd * 2.0)
            if pnl is None:
                reply = "Invalid amount. Example: /win 10 or /win $10.50"
            else:
                self.store.log_manual_outcome("win", pnl)
                self.store.set_state("active_trade", "")
                w, l = record_daily_outcome(self.store, "win")
                reply = f"Logged WIN (+${pnl:.2f}). Active trade cleared. Today: {w}/1 wins, {l}/2 losses."
        elif cmd == "/loss":
            amt = _parse_usd_arg(parts, self.risk_usd)
            if amt is None:
                reply = "Invalid amount. Example: /loss 5 or /loss $5.20"
            else:
                pnl = -amt
                self.store.log_manual_outcome("loss", pnl)
                self.store.set_state("active_trade", "")
                w, l = record_daily_outcome(self.store, "loss")
                reply = f"Logged LOSS (${pnl:.2f}). Active trade cleared. Today: {w}/1 wins, {l}/2 losses."
        elif cmd == "/be":
            self.store.log_manual_outcome("be", 0.0)
            self.store.set_state("active_trade", "")
            reply = "Logged BREAKEVEN ($0.00). Active trade cleared; daily cap unchanged."
        elif cmd == "/skip":
            self.store.log_manual_outcome("skip", 0.0)
            self.store.set_state("active_trade", "")
            reply = "Marked latest alert as SKIPPED. Active trade cleared."
        elif cmd == "/stats":
            s = self.store.get_journal_stats()
            reply = (
                f"Manual Journal Stats:\n"
                f"Trades: {s['total']} | W: {s['wins']} | L: {s['losses']} | BE: {s['be']}\n"
                f"Net P/L: ${s['net_usd']:+.2f}"
            )
        elif cmd == "/refresh":
            if self.refresh_callback is None:
                reply = "Refresh callback not configured."
            else:
                try:
                    reply = self.refresh_callback()
                except Exception as exc:
                    reply = f"Refresh failed: {type(exc).__name__}: {exc}"
        elif cmd == "/pause":
            self.store.set_state("paused", "true")
            reply = "Alert delivery PAUSED."
        elif cmd == "/resume":
            self.store.set_state("paused", "false")
            reply = "Alert delivery RESUMED."
        else:
            reply = "Unknown command. Send /help."

        self.send_message(reply)

    def run(self):
        me = self.get_me()
        print(f"Telegram bot connected: @{me.get('username')}")
        self.send_message("LiquiditySweep Intelligence is ONLINE (EUR/USD | Read-Only Alerts).")
        while True:
            try:
                updates = self._call(
                    "getUpdates",
                    {"offset": self.offset, "timeout": 20, "allowed_updates": ["message"]},
                    timeout=25,
                )
                for update in updates:
                    self.offset = max(self.offset, update["update_id"] + 1)
                    self._handle(update)
            except KeyboardInterrupt:
                print("Telegram bot stopped.")
                break
            except Exception as exc:
                print(f"Telegram polling error: {exc}")
                time.sleep(self.poll_seconds)