import argparse
import threading
import os
import time
from dotenv import load_dotenv
from liquiditysweep.config import Settings
from liquiditysweep.mt5_feed import run_mt5_test

from liquiditysweep.storage import Store
from liquiditysweep.telegram_bot import TelegramBot
from liquiditysweep.providers import TwelveDataProvider
from liquiditysweep.health import assess_system_health
from liquiditysweep.live_analysis import LiveAnalysisService, format_setup_message
from liquiditysweep.quality import (
    assess_quote,
    assess_candles,
    assess_candle_series,
)

def _seconds_until_next_boundary(interval_seconds: int = 300, buffer_seconds: int = 30) -> float:
    now_ts = time.time()
    current_target = (int(now_ts) // interval_seconds) * interval_seconds + buffer_seconds
    if current_target > now_ts + 1.0:
        return current_target - now_ts
    next_target = ((int(now_ts) // interval_seconds) + 1) * interval_seconds + buffer_seconds
    return max(1.0, next_target - now_ts)

def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description="LiquiditySweep Intelligence — demo-only research and alerting")
    parser.add_argument("command", choices=[
    "doctor",
    "mt5-test",
    "init-db",
    "collect-twelve",
    "analyse-twelve",
    "run",
    "monitor-twelve",
    "provider-status",
    "telegram-test",
    "telegram-run",
])
    args = parser.parse_args()
    settings = Settings.from_env()
    if args.command == "doctor":
        print("LiquiditySweep Intelligence — updated starter build")
        print(f"Environment: {settings.app_env} | Instrument: {settings.symbol}")
        print(f"MT5 enabled: {settings.mt5_enabled} | Demo-only guard: {settings.mt5_demo_only}")
        print(f"Twelve Data key configured: {bool(settings.twelve_data_api_key)}")
        print(f"Telegram enabled: {settings.telegram_enabled}")
        print(f"Telegram token configured: {bool(settings.telegram_bot_token)}")
        print(f"Telegram allow-list configured: {bool(settings.telegram_allowed_user_id)}")
        print("Setup evaluation: IMPLEMENTED (shadow/manual review only)")
        print("Performance probabilities: NOT IMPLEMENTED; data schema is prepared")
        print("Order placement/modification/closure: NOT IMPLEMENTED")
        print("Funded-account connection: NOT INCLUDED")

    elif args.command == "mt5-test":
        run_mt5_test(settings)

    elif args.command == "run":
        if not settings.twelve_data_api_key:
            raise SystemExit("Twelve Data API key missing. Check .env.")
        store = Store(settings.db_path)
        provider = TwelveDataProvider(settings.twelve_data_api_key)
        risk_usd = float(os.getenv("RISK_USD", "5.0"))
        bot = None
        if settings.telegram_enabled:
            bot = TelegramBot(
                settings.telegram_bot_token,
                settings.telegram_allowed_user_id,
                store,
                settings.telegram_poll_seconds,
                risk_usd=risk_usd,
            )
        service = LiveAnalysisService(
            provider=provider, store=store, symbol=settings.twelve_data_symbol,
            telegram_bot=bot, risk_usd=risk_usd,
        )
        if bot is not None:
            bot.refresh_callback = lambda: format_setup_message(service.analyse_once(force_fetch=True))

        interval = max(60, int(os.getenv("MONITOR_INTERVAL_SECONDS", "300")))

        def monitor_loop():
            print(f"Monitor started: {settings.twelve_data_symbol} | Risk=${risk_usd:.2f} | Aligned={interval}s (+30s buffer)")
            while True:
                try:
                    service.check_active_trade_reminders()
                    rep = service.analyse_once()
                    print(f"[{rep.analysed_at_utc:%H:%M:%S} UTC] {rep.decision} — {rep.reason}")
                except Exception as exc:
                    print(f"Monitor error: {type(exc).__name__}: {exc}")
                wait_s = _seconds_until_next_boundary(interval, buffer_seconds=30)
                time.sleep(wait_s)

        t = threading.Thread(target=monitor_loop, daemon=True)
        t.start()
        try:
            if bot is not None:
                bot.run()
            else:
                while True:
                    time.sleep(60)
        except KeyboardInterrupt:
            print("\nStopped.")
        finally:
            service.close()

    elif args.command == "init-db":
        Store(settings.db_path)
    
    elif args.command == "provider-status":
        store = Store(settings.db_path)

        try:
            provider = "twelve_data"

            state = store.get_provider_health(provider)
            events = store.get_provider_health_events(
                provider,
                limit=10,
            )

            print("\nPROVIDER HEALTH")
            print("=" * 40)

            if state is None:
                print("No health status recorded yet.")
            else:
                print(f"Provider: {provider}")
                print(f"Status: {state['status']}")
                print(f"Updated: {state['updated_at_utc']}")
                print(f"Details: {state['details_json']}")

            print("\nRECENT STATUS TRANSITIONS")

            if not events:
                print("No transitions recorded yet.")
            else:
                for event in events:
                    print(
                        f"{event['changed_at_utc']} | "
                        f"{event['previous_status']} -> "
                        f"{event['current_status']}"
                    )

        finally:
            store.close()

    elif args.command == "collect-twelve":
        if not settings.twelve_data_api_key:
            raise SystemExit(
            "Twelve Data API key missing. Check your .env file."
        )

        store = Store(settings.db_path)
        provider = TwelveDataProvider(settings.twelve_data_api_key)

        try:
            print("Starting Twelve Data collection...")

            # 1. Collect and store quote
            try:
                quote = provider.get_quote(settings.twelve_data_symbol)
            except Exception as exc:
                store.record_provider_health(
                "twelve_data",
                "unavailable",
                {"error": str(exc)},
            )
                raise
            quote_id = store.save_quote(quote)

            # 2. Assess quote quality
            quote_quality = assess_quote(quote)

            print("\nQUOTE QUALITY")
            print(f"Symbol: {quote.symbol}")
            print(f"Price: {quote.last_price}")
            print(f"Age: {quote_quality.age_seconds:.1f} seconds")
            print(f"Fresh: {quote_quality.fresh}")
            print(f"Execution ready: {quote_quality.execution_ready}")
            print(f"Database ID: {quote_id}")

            for reason in quote_quality.reasons:
                print(f"WARNING: {reason}")

            # 3. Collect, assess and store candles
            total_candles = 0
            timeframe_results = []
            candles_by_timeframe = {}

            print("\nCANDLE QUALITY")

            for timeframe in ["M5", "M15", "H1", "H4"]:
                try:
                    candles = provider.get_candles(
                    settings.twelve_data_symbol,
                    timeframe,
                    100,
                )
                except Exception as exc:
                    store.record_provider_health(
                        "twelve_data",
                        "unavailable",
                        {
                            "error": str(exc),
                            "timeframe": timeframe,
                        },
                    )
                    raise

                candles_by_timeframe[timeframe] = candles

                # Structural and forming-candle assessment
                quality = assess_candles(candles)

                # Session-aware freshness and missing-candle assessment
                series_quality = assess_candle_series(candles)

                # Preserve raw observations, including incomplete candles.
                saved = store.save_candles(candles)
                total_candles += saved

                timeframe_results.append(
                   (timeframe, quality, series_quality)
             )

                print(f"\nTimeframe: {timeframe}")
                print(f"Retrieved: {len(candles)}")
                print(f"Stored: {saved}")

                print("\n  STRUCTURAL QUALITY")
                print(f"  Dataset valid: {quality.valid}")
                print(f"  All candles complete: {quality.complete}")
                print(
                    f"  Duplicate timestamps: "
                    f"{len(quality.duplicate_timestamps)}"
                )
                print(
                    f"  Forming candles: "
                    f"{len(quality.incomplete_timestamps)}"
                )

                print("\n  SESSION-AWARE QUALITY")
                print(f"  Forex market open: {series_quality.market_open}")
                print(f"  Series valid: {series_quality.valid}")
                print(f"  Series fresh: {series_quality.fresh}")
                print(f"  Series stale: {series_quality.stale}")
                print(
                    f"  Missing candles: "
                    f"{len(series_quality.missing_timestamps)}"
                )

                if series_quality.latest_completed_at_utc:
                    print(
                        "  Latest completed candle: "
                        f"{series_quality.latest_completed_at_utc.isoformat()}"
                    )
                else:
                    print("  Latest completed candle: unavailable")

                if series_quality.age_seconds is not None:
                    print(
                        f"  Completed-candle age: "
                        f"{series_quality.age_seconds:.1f} seconds"
                    )
                else:
                    print("  Completed-candle age: not evaluated")

                if series_quality.missing_timestamps:
                    print("  Missing candle timestamps (first 5):")
                    for timestamp in series_quality.missing_timestamps[:5]:
                        print(f"    {timestamp.isoformat()}")

                for reason in quality.reasons:
                    print(f"  WARNING: {reason}")

                for reason in series_quality.reasons:
                    print(f"  WARNING: {reason}")

            # 4. Final collection report
            print("\nCOLLECTION COMPLETED")
            print("Quote records stored: 1")
            print(f"Candle records stored: {total_candles}")
            print(f"Total records stored: {1 + total_candles}")

            print("\nDATA QUALITY SUMMARY")
            print(f"Quote fresh: {quote_quality.fresh}")
            print(
                f"Quote execution ready: "
                f"{quote_quality.execution_ready}"
            )

            print("\nTIMEFRAME SUMMARY")

            for timeframe, quality, series_quality in timeframe_results:
                print(
                    f"{timeframe}: "
                    f"Valid={quality.valid}, "
                    f"Complete={quality.complete}, "
                    f"Fresh={series_quality.fresh}, "
                    f"Missing={len(series_quality.missing_timestamps)}, "
                    f"Stale={series_quality.stale}"
                )

            print(
            "\nNo trading signals generated. "
            "Collection and trading eligibility are separate."
            )
            # 5. Central system health assessment
            health = assess_system_health(
                quote,
                candles_by_timeframe,
            )
            provider_status = (
                "healthy" if health.data_healthy else "degraded"
            )

            store.record_provider_health(
                "twelve_data",
                provider_status,
                {
                    "data_healthy": health.data_healthy,
                    "analysis_ready": health.analysis_ready,
                    "execution_ready": health.execution_ready,
                    "quote_age_seconds": health.quote_age_seconds,
                    "blockers": list(health.blockers),
                    "warnings": list(health.warnings),
                },
            )

            print("\n" + "=" * 45)
            print("SYSTEM HEALTH REPORT")
            print("=" * 45)

            print(f"Data healthy: {health.data_healthy}")
            print(f"Analysis ready: {health.analysis_ready}")
            print(f"Execution ready: {health.execution_ready}")

            print(f"\nQuote age: {health.quote_age_seconds:.1f} seconds")

            print("\nTIMEFRAME HEALTH")

            for timeframe, result in health.timeframe_results.items():
                print(
                f"{timeframe}: "
                f"Valid={result['valid']} | "
                f"Fresh={result['fresh']} | "
                f"Stale={result['stale']} | "
                f"Missing={result['missing']} | "
                f"Duplicates={result['duplicates']}"
                )

            if health.blockers:
                print("\nBLOCKERS:")
                for blocker in health.blockers:
                    print(f"- {blocker}")

            if health.warnings:
                print("\nWARNINGS:")
                for warning in health.warnings:
                    print(f"- {warning}")

            print("=" * 45)

        finally:
            provider.close()

        print(f"SQLite database initialized at {settings.db_path}")
    elif args.command in {"analyse-twelve", "monitor-twelve"}:
        if not settings.twelve_data_api_key:
            raise SystemExit("Twelve Data API key missing. Check your .env file.")

        store = Store(settings.db_path)
        provider = TwelveDataProvider(settings.twelve_data_api_key)
        bot = None
        if settings.telegram_enabled:
            bot = TelegramBot(
                settings.telegram_bot_token,
                settings.telegram_allowed_user_id,
                store,
                settings.telegram_poll_seconds,
            )

        service = LiveAnalysisService(
            provider=provider,
            store=store,
            symbol=settings.twelve_data_symbol,
            telegram_bot=bot,
        )

        interval_seconds = max(
            60,
            int(os.getenv("MONITOR_INTERVAL_SECONDS", "300")),
        )

        try:
            if args.command == "analyse-twelve":
                report = service.analyse_once()
                print(format_setup_message(report))
                print(f"Signal ID: {report.signal_id or 'none'}")
                print(f"Telegram alert sent: {report.alert_sent}")
            else:
                print(
                    f"Starting read-only shadow monitoring for "
                    f"{settings.twelve_data_symbol}; interval={interval_seconds}s."
                )
                print("Press Ctrl+C to stop. No orders can be placed.")
                while True:
                    try:
                        report = service.analyse_once()
                        print("\n" + format_setup_message(report))
                        print(f"Signal ID: {report.signal_id or 'none'}")
                    except Exception as exc:
                        store.record_provider_health(
                            "twelve_data",
                            "unavailable",
                            {"error": f"{type(exc).__name__}: {exc}"},
                        )
                        print(f"Analysis cycle failed safely: {type(exc).__name__}: {exc}")
                    time.sleep(interval_seconds)
        except KeyboardInterrupt:
            print("\nShadow monitoring stopped.")
        finally:
            service.close()

    elif args.command in {"telegram-test", "telegram-run"}:
        if not settings.telegram_enabled:
            raise SystemExit("Telegram disabled. Set TELEGRAM_ENABLED=true in your local .env.")
        store = Store(settings.db_path)
        bot = TelegramBot(settings.telegram_bot_token, settings.telegram_allowed_user_id, store, settings.telegram_poll_seconds)
        if args.command == "telegram-test":
            me = bot.get_me()
            bot.send_message("LiquiditySweep Intelligence test message. Private bot connection is working; no trading functions are active.")
            print(f"Test message sent via @{me.get('username')}.")
        else:
            if not settings.twelve_data_api_key:
                raise SystemExit("Twelve Data API key missing; /refresh cannot run without it.")
            provider = TwelveDataProvider(settings.twelve_data_api_key)
            service = LiveAnalysisService(
                provider=provider,
                store=store,
                symbol=settings.twelve_data_symbol,
            )
            bot.refresh_callback = lambda: format_setup_message(
                service.analyse_once()
            )
            try:
                bot.run()
            finally:
                service.close()

if __name__ == "__main__":
    main()
