import pandas as pd

TIMEFRAMES = {
    "M1": "TIMEFRAME_M1", "M5": "TIMEFRAME_M5", "M15": "TIMEFRAME_M15",
    "M30": "TIMEFRAME_M30", "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4",
}

def run_mt5_test(settings):
    if not settings.mt5_enabled:
        raise SystemExit("MT5 is disabled. Enable only for an independent demo terminal.")
    if not settings.mt5_demo_only:
        raise SystemExit("Safety stop: MT5_DEMO_ONLY must remain true.")
    try:
        import MetaTrader5 as mt5
    except ImportError:
        raise SystemExit("MetaTrader5 package missing. Run pip install -r requirements.txt")
    if not mt5.initialize():
        raise SystemExit(f"MT5 initialize failed: {mt5.last_error()}")
    try:
        account = mt5.account_info()
        if account is None:
            raise SystemExit(f"Could not read MT5 account mode: {mt5.last_error()}")
        if account.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
            raise SystemExit("SAFETY BLOCK: connected account is not DEMO. No price data requested.")
        # Require an exact independent-demo server allow-list; blank means blocked.
        server = str(getattr(account, "server", "") or "")
        if not settings.mt5_allowed_server:
            raise SystemExit("SAFETY BLOCK: set MT5_ALLOWED_SERVER to the exact independent demo server name.")
        if server.lower() != settings.mt5_allowed_server.lower():
            raise SystemExit("SAFETY BLOCK: connected MT5 server does not match MT5_ALLOWED_SERVER.")
        if "alpha" in server.lower():
            raise SystemExit("SAFETY BLOCK: Alpha-branded server is not permitted in this demo-only build.")
        if settings.mt5_timeframe not in TIMEFRAMES:
            raise SystemExit(f"Unsupported timeframe: {settings.mt5_timeframe}")
        symbol = settings.mt5_symbol
        if not mt5.symbol_select(symbol, True):
            raise SystemExit(f"Cannot select {symbol}; check broker symbol/suffix.")
        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            raise SystemExit(f"No tick available: {mt5.last_error()}")
        timeframe = getattr(mt5, TIMEFRAMES[settings.mt5_timeframe])
        rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, settings.mt5_bars)
        if rates is None or len(rates) == 0:
            raise SystemExit(f"No candles returned: {mt5.last_error()}")
        df = pd.DataFrame(rates)
        df["time_utc"] = pd.to_datetime(df["time"], unit="s", utc=True)
        print("MT5 DEMO READ-ONLY TEST PASSED")
        print(f"Symbol: {symbol} | Bid: {tick.bid} | Ask: {tick.ask}")
        print(f"Spread (price units): {tick.ask - tick.bid:.6f}")
        print(f"Timeframe: {settings.mt5_timeframe} | Candles: {len(df)}")
        print(f"Latest candle UTC: {df.iloc[-1]['time_utc']}")
        print(df[["time_utc", "open", "high", "low", "close", "tick_volume"]].tail(5).to_string(index=False))
        print("No orders were sent.")
    finally:
        mt5.shutdown()
