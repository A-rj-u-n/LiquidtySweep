
import sqlite3
from pathlib import Path

DATABASE = Path("data/dukascopy_ticks.db")

TIMEFRAMES = {
    "M1": 60_000,
    "M5": 300_000,
    "M15": 900_000,
    "M30": 1_800_000,
    "H1": 3_600_000,
    "H4": 14_400_000,
}


def initialize_candle_table(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS historical_candles (
            timeframe TEXT NOT NULL,
            open_time_ms INTEGER NOT NULL,

            bid_open REAL NOT NULL,
            bid_high REAL NOT NULL,
            bid_low REAL NOT NULL,
            bid_close REAL NOT NULL,

            ask_open REAL NOT NULL,
            ask_high REAL NOT NULL,
            ask_low REAL NOT NULL,
            ask_close REAL NOT NULL,

            average_spread REAL NOT NULL,
            maximum_spread REAL NOT NULL,
            tick_count INTEGER NOT NULL,

            is_complete INTEGER NOT NULL,

            PRIMARY KEY (timeframe, open_time_ms)
        )
    """)

    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_historical_candles_time
        ON historical_candles(timeframe, open_time_ms)
    """)

    connection.commit()


def new_candle(timestamp, bid, ask):
    spread = ask - bid

    return {
        "open_time_ms": timestamp,
        "bid_open": bid,
        "bid_high": bid,
        "bid_low": bid,
        "bid_close": bid,
        "ask_open": ask,
        "ask_high": ask,
        "ask_low": ask,
        "ask_close": ask,
        "spread_total": spread,
        "maximum_spread": spread,
        "tick_count": 1,
    }


def update_candle(candle, bid, ask):
    spread = ask - bid

    candle["bid_high"] = max(candle["bid_high"], bid)
    candle["bid_low"] = min(candle["bid_low"], bid)
    candle["bid_close"] = bid

    candle["ask_high"] = max(candle["ask_high"], ask)
    candle["ask_low"] = min(candle["ask_low"], ask)
    candle["ask_close"] = ask

    candle["spread_total"] += spread
    candle["maximum_spread"] = max(
        candle["maximum_spread"],
        spread,
    )

    candle["tick_count"] += 1


def save_candle(connection, timeframe, candle, complete):
    average_spread = (
        candle["spread_total"] / candle["tick_count"]
    )

    connection.execute("""
        INSERT OR REPLACE INTO historical_candles (
            timeframe,
            open_time_ms,
            bid_open,
            bid_high,
            bid_low,
            bid_close,
            ask_open,
            ask_high,
            ask_low,
            ask_close,
            average_spread,
            maximum_spread,
            tick_count,
            is_complete
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        timeframe,
        candle["open_time_ms"],
        candle["bid_open"],
        candle["bid_high"],
        candle["bid_low"],
        candle["bid_close"],
        candle["ask_open"],
        candle["ask_high"],
        candle["ask_low"],
        candle["ask_close"],
        average_spread,
        candle["maximum_spread"],
        candle["tick_count"],
        int(complete),
    ))


def generate_historical_candles(db_path=DATABASE):
    connection = sqlite3.connect(db_path)

    try:
        initialize_candle_table(connection)

        active = {
            timeframe: None
            for timeframe in TIMEFRAMES
        }

        totals = {
            timeframe: 0
            for timeframe in TIMEFRAMES
        }

        cursor = connection.execute("""
            SELECT timestamp_ms, bid, ask
            FROM ticks
            ORDER BY timestamp_ms
        """)

        processed = 0

        while True:
            rows = cursor.fetchmany(20_000)

            if not rows:
                break

            for timestamp, bid, ask in rows:
                processed += 1

                for timeframe, interval in TIMEFRAMES.items():
                    bucket = (timestamp // interval) * interval
                    current = active[timeframe]

                    if current is None:
                        active[timeframe] = new_candle(
                            bucket, bid, ask
                        )

                    elif bucket == current["open_time_ms"]:
                        update_candle(current, bid, ask)

                    elif bucket > current["open_time_ms"]:
                        save_candle(
                            connection,
                            timeframe,
                            current,
                            complete=True,
                        )

                        totals[timeframe] += 1

                        active[timeframe] = new_candle(
                            bucket, bid, ask
                        )

                    else:
                        raise ValueError(
                            "Tick timestamps are not ordered."
                        )

            connection.commit()

            if processed % 100_000 < 20_000:
                print(f"Processed {processed:,} ticks")

        # The last candle in each timeframe cannot be
        # confirmed complete without a subsequent tick.
        for timeframe, candle in active.items():
            if candle is not None:
                save_candle(
                    connection,
                    timeframe,
                    candle,
                    complete=False,
                )

                totals[timeframe] += 1

        connection.commit()

        print("\nHISTORICAL CANDLE GENERATION")
        print("=" * 45)

        for timeframe, count in totals.items():
            print(f"{timeframe}: {count:,} candles")

        print(f"\nTicks processed: {processed:,}")
        print(f"Database: {db_path}")

    finally:
        connection.close()


if __name__ == "__main__":
    generate_historical_candles()
