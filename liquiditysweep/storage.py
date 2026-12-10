
from pathlib import Path
import json
import sqlite3
from datetime import datetime, timezone


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def to_utc_string(value):
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware.")
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds")


class Store:
    def __init__(self, db_path="data/liquiditysweep.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def connect(self):
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        return con

    def initialize(self):
        with self.connect() as con:
            con.executescript("""
            CREATE TABLE IF NOT EXISTS feed_observations (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              source TEXT NOT NULL,
              symbol TEXT NOT NULL,
              observed_at_utc TEXT NOT NULL,
              bid REAL,
              ask REAL,
              candle_time_utc TEXT,
              timeframe TEXT,
              open REAL,
              high REAL,
              low REAL,
              close REAL,
              created_at_utc TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS signals (
              signal_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, direction TEXT,
              signal_type TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'OPEN',
              created_at_utc TEXT NOT NULL, detected_at_utc TEXT,
              telegram_sent_at_utc TEXT, entry_reference REAL, stop_loss REAL,
              take_profit REAL, risk_cash REAL, reward_risk REAL, setup_score REAL,
              session_name TEXT, timeframe_context TEXT, payload_json TEXT NOT NULL,
              outcome TEXT, outcome_r REAL, outcome_checked_at_utc TEXT,
              executed INTEGER, missed_reason TEXT
            );

            CREATE TABLE IF NOT EXISTS actual_trades (
              id INTEGER PRIMARY KEY AUTOINCREMENT, signal_id TEXT,
              entry_time_utc TEXT, exit_time_utc TEXT, direction TEXT,
              entry_price REAL, exit_price REAL, volume REAL, gross_pnl REAL,
              costs REAL, net_pnl REAL, outcome TEXT, notes TEXT,
              FOREIGN KEY(signal_id) REFERENCES signals(signal_id)
            );

            CREATE TABLE IF NOT EXISTS latency_events (
              id INTEGER PRIMARY KEY AUTOINCREMENT, signal_id TEXT,
              event_name TEXT NOT NULL, event_time_utc TEXT NOT NULL,
              details_json TEXT, FOREIGN KEY(signal_id) REFERENCES signals(signal_id)
            );

            CREATE TABLE IF NOT EXISTS bot_state (
              key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at_utc TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_signals_created
            ON signals(created_at_utc);

            CREATE INDEX IF NOT EXISTS idx_latency_signal
            ON latency_events(signal_id);


            CREATE TABLE IF NOT EXISTS provider_health_checks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL,
                checked_at_utc TEXT NOT NULL,
                status TEXT NOT NULL,
                details_json TEXT NOT NULL
            );


            CREATE TABLE IF NOT EXISTS provider_health_state (
            provider TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            updated_at_utc TEXT NOT NULL,
            details_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS provider_health_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider TEXT NOT NULL,
            previous_status TEXT,
            current_status TEXT NOT NULL,
            changed_at_utc TEXT NOT NULL,
            details_json TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_provider_health_checks
            ON provider_health_checks(provider, checked_at_utc);

            CREATE INDEX IF NOT EXISTS idx_provider_health_events
            ON provider_health_events(provider, changed_at_utc);    
            """)

            # Additive migration: preserve existing observations and tables.
            columns = {
                row["name"]
                for row in con.execute(
                    "PRAGMA table_info(feed_observations)"
                ).fetchall()
            }

            migrations = {
                "received_at_utc": "TEXT",
                "last_price": "REAL",
                "volume": "REAL",
                "record_type": "TEXT",
            }

            for column, sql_type in migrations.items():
                if column not in columns:
                    con.execute(
                        f"ALTER TABLE feed_observations "
                        f"ADD COLUMN {column} {sql_type}"
                    )

            con.execute("""
                CREATE INDEX IF NOT EXISTS idx_feed_source_symbol
                ON feed_observations(source, symbol)
            """)

            # Clean up any legacy duplicate candles before enforcing the unique index
            con.execute("""
                DELETE FROM feed_observations
                WHERE record_type = 'candle'
                  AND id NOT IN (
                      SELECT MAX(id)
                      FROM feed_observations
                      WHERE record_type = 'candle'
                      GROUP BY source, symbol, timeframe, candle_time_utc
                  )
            """)

            con.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_feed_candles_unique
                ON feed_observations(source, symbol, timeframe, candle_time_utc)
                WHERE record_type = 'candle'
            """)

            con.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_feed_candles_unique
                ON feed_observations(source, symbol, timeframe, candle_time_utc)
                WHERE record_type = 'candle'
            """)

    def save_quote(self, quote):
        observed = to_utc_string(quote.observed_at_utc)
        received = to_utc_string(quote.received_at_utc)

        with self.connect() as con:
            cursor = con.execute("""
                INSERT INTO feed_observations (
                    source, symbol, observed_at_utc,
                    bid, ask, created_at_utc,
                    received_at_utc, last_price, record_type
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'quote')
            """, (
                quote.source,
                quote.symbol,
                observed,
                quote.bid,
                quote.ask,
                utc_now(),
                received,
                quote.last_price,
            ))

            return cursor.lastrowid

    def save_candles(self, candles):
        records = list(candles)

        if not records:
            return 0

        received = utc_now()
        created = utc_now()

        rows = []

        for candle in records:
            rows.append((
                candle.source,
                candle.symbol,
                to_utc_string(candle.observed_at_utc),
                to_utc_string(candle.candle_time_utc),
                candle.timeframe,
                candle.open,
                candle.high,
                candle.low,
                candle.close,
                candle.volume,
                received,
                created,
                "candle",
            ))

        with self.connect() as con:
            con.executemany("""
                INSERT OR IGNORE INTO feed_observations (
                    source, symbol, observed_at_utc,
                    candle_time_utc, timeframe,
                    open, high, low, close, volume,
                    received_at_utc, created_at_utc, record_type
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, rows)

        return len(rows)

    def get_recent_observations(self, source=None, symbol=None, limit=20):
        if limit < 1:
            raise ValueError("Limit must be positive.")

        query = "SELECT * FROM feed_observations WHERE 1=1"
        params = []

        if source:
            query += " AND source = ?"
            params.append(source)

        if symbol:
            query += " AND symbol = ?"
            params.append(symbol)

        query += " ORDER BY id DESC LIMIT ?"
        params.append(limit)

        with self.connect() as con:
            return con.execute(query, params).fetchall()

    def log_latency(self, signal_id, event_name, details=None):
        with self.connect() as con:
            con.execute(
                "INSERT INTO latency_events(signal_id,event_name,event_time_utc,details_json) VALUES(?,?,?,?)",
                (signal_id, event_name, utc_now(), json.dumps(details or {})),
            )

    def set_state(self, key, value):
        with self.connect() as con:
            con.execute(
                "INSERT INTO bot_state(key,value,updated_at_utc) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET "
                "value=excluded.value, updated_at_utc=excluded.updated_at_utc",
                (key, str(value), utc_now()),
            )

    def get_state(self, key, default=None):
        with self.connect() as con:
            row = con.execute(
                "SELECT value FROM bot_state WHERE key=?", (key,)
            ).fetchone()
            return row["value"] if row else default


    def record_provider_health(
        self,
        provider,
        status,
        details=None,
        checked_at=None,
    ):
        allowed_statuses = {
            "healthy",
            "degraded",
            "unavailable",
        }

        if status not in allowed_statuses:
            raise ValueError("Invalid provider health status.")

        checked_at = checked_at or datetime.now(timezone.utc)
        checked_at_string = to_utc_string(checked_at)

        details = details or {}
        details_json = json.dumps(details)

        with self.connect() as con:
            previous = con.execute(
                """
                SELECT status
                FROM provider_health_state
                WHERE provider = ?
                """,
                (provider,),
            ).fetchone()

            previous_status = (
                previous["status"] if previous else None
            )

            cursor = con.execute(
                """
                INSERT INTO provider_health_checks (
                    provider,
                    checked_at_utc,
                    status,
                    details_json
                )
                VALUES (?, ?, ?, ?)
                """,
                (
                    provider,
                    checked_at_string,
                    status,
                    details_json,
                ),
            )

            if previous_status != status:
                con.execute(
                    """
                    INSERT INTO provider_health_events (
                        provider,
                        previous_status,
                        current_status,
                        changed_at_utc,
                        details_json
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        provider,
                        previous_status,
                        status,
                        checked_at_string,
                        details_json,
                    ),
                )

            con.execute(
                """
                INSERT INTO provider_health_state (
                    provider,
                    status,
                    updated_at_utc,
                    details_json
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(provider) DO UPDATE SET
                    status = excluded.status,
                    updated_at_utc = excluded.updated_at_utc,
                    details_json = excluded.details_json
                """,
                (
                    provider,
                    status,
                    checked_at_string,
                    details_json,
                ),
            )

            return cursor.lastrowid

    def get_provider_health(self, provider):
        with self.connect() as con:
            row = con.execute(
                """
                SELECT *
                FROM provider_health_state
                WHERE provider = ?
                """,
                (provider,),
            ).fetchone()

            if row is None:
                return None

            return dict(row)

    def get_provider_health_events(self, provider, limit=20):
        if limit < 1:
            raise ValueError("Limit must be positive.")

        with self.connect() as con:
            return con.execute(
                """
                SELECT *
                FROM provider_health_events
                WHERE provider = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (provider, limit),
            ).fetchall()

    @staticmethod
    def _json_default(value):
        if hasattr(value, "isoformat"):
            return value.isoformat()
        if hasattr(value, "__dict__"):
            return value.__dict__
        return str(value)

    def record_setup_candidate(
        self,
        signal_id,
        evaluation,
        market_assessment=None,
    ):
        """Insert a candidate once; return True only for a new candidate."""
        plan = evaluation.trade_plan
        if plan is None:
            raise ValueError("A setup candidate must contain a trade plan")
        if not signal_id:
            raise ValueError("signal_id is required")

        payload = {
            "evaluation": {
                "symbol": evaluation.symbol,
                "decision": evaluation.decision,
                "direction": evaluation.direction,
                "reason": evaluation.reason,
                "checks_passed": list(evaluation.checks_passed),
            },
            "trade_plan": {
                key: getattr(plan, key)
                for key in plan.__dataclass_fields__
            },
        }
        context = {}
        session_name = None
        if market_assessment is not None:
            context = {
                "overall_bias": market_assessment.overall_bias,
                "alignment": market_assessment.alignment,
                "market_status": market_assessment.market_status,
                "trading_session": market_assessment.trading_session,
                "analysed_at_utc": market_assessment.analysed_at_utc.isoformat(),
            }
            session_name = market_assessment.trading_session

        now = utc_now()
        with self.connect() as con:
            cursor = con.execute(
                """
                INSERT OR IGNORE INTO signals (
                    signal_id, symbol, direction, signal_type, status,
                    created_at_utc, detected_at_utc, entry_reference,
                    stop_loss, take_profit, risk_cash, reward_risk,
                    session_name, timeframe_context, payload_json, executed
                ) VALUES (?, ?, ?, 'SETUP_CANDIDATE', 'OPEN', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    signal_id,
                    plan.symbol,
                    plan.direction,
                    now,
                    now,
                    plan.entry_reference_price,
                    plan.stop_loss,
                    plan.take_profit,
                    plan.planned_risk_amount,
                    plan.reward_risk_ratio,
                    session_name,
                    json.dumps(context, default=self._json_default),
                    json.dumps(payload, default=self._json_default),
                ),
            )
            return cursor.rowcount == 1

    def mark_signal_telegram_sent(self, signal_id):
        with self.connect() as con:
            cursor = con.execute(
                "UPDATE signals SET telegram_sent_at_utc = ? WHERE signal_id = ?",
                (utc_now(), signal_id),
            )
            return cursor.rowcount == 1

    def get_signal(self, signal_id):
        with self.connect() as con:
            row = con.execute(
                "SELECT * FROM signals WHERE signal_id = ?",
                (signal_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_latest_signal(self):
        with self.connect() as con:
            row = con.execute(
                "SELECT * FROM signals ORDER BY created_at_utc DESC LIMIT 1"
            ).fetchone()
            return dict(row) if row else None

    def record_prop_signal(self, signal_id: str, ticket, session_name: str = "ACTIVE") -> bool:
        plan = ticket.plan
        payload = {
            "strategy": plan.strategy,
            "direction": plan.direction,
            "reason": plan.reason,
            "lots": ticket.lots,
            "planned_risk_usd": ticket.planned_risk_usd,
            "be_trigger_price": ticket.be_trigger_price,
            "be_stop_price": ticket.be_stop_price,
            "max_chase_price": ticket.max_chase_price,
            "expires_at_utc": ticket.expires_at_utc.isoformat(),
        }
        now = utc_now()
        with self.connect() as con:
            cursor = con.execute(
                """
                INSERT OR IGNORE INTO signals (
                    signal_id, symbol, direction, signal_type, status,
                    created_at_utc, detected_at_utc, entry_reference,
                    stop_loss, take_profit, risk_cash, reward_risk,
                    session_name, timeframe_context, payload_json, executed
                ) VALUES (?, ?, ?, ?, 'OPEN', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    signal_id, "EUR/USD", plan.direction, plan.strategy.upper(),
                    now, now, plan.entry_ref, plan.stop_loss, plan.take_profit,
                    ticket.planned_risk_usd, 2.0, session_name, "{}",
                    json.dumps(payload),
                ),
            )
            return cursor.rowcount == 1

    def log_manual_outcome(self, outcome: str, pnl_usd: float = 0.0) -> str:
        latest = self.get_latest_signal()
        sig_id = latest["signal_id"] if latest else None
        now = utc_now()
        with self.connect() as con:
            if sig_id:
                con.execute(
                    "UPDATE signals SET status = 'CLOSED', outcome = ?, executed = ? WHERE signal_id = ?",
                    (outcome.upper(), 0 if outcome == "skip" else 1, sig_id),
                )
            if outcome != "skip":
                con.execute(
                    """
                    INSERT INTO actual_trades (signal_id, entry_time_utc, exit_time_utc, net_pnl, outcome)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (sig_id, now, now, pnl_usd, outcome.upper()),
                )
        return sig_id or "manual"

    def get_journal_stats(self) -> dict:
        with self.connect() as con:
            rows = con.execute("SELECT outcome, net_pnl FROM actual_trades").fetchall()
        wins = sum(1 for r in rows if r["outcome"] == "WIN")
        losses = sum(1 for r in rows if r["outcome"] == "LOSS")
        be = sum(1 for r in rows if r["outcome"] == "BE")
        net = sum(float(r["net_pnl"] or 0.0) for r in rows)
        return {"total": len(rows), "wins": wins, "losses": losses, "be": be, "net_usd": round(net, 2)}
