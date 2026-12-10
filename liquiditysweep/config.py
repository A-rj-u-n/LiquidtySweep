import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    app_env: str
    symbol: str
    db_path: str
    mt5_enabled: bool
    mt5_demo_only: bool
    mt5_allowed_server: str
    mt5_symbol: str
    mt5_timeframe: str
    mt5_bars: int
    twelve_data_api_key: str
    twelve_data_symbol: str
    telegram_enabled: bool
    telegram_bot_token: str
    telegram_allowed_user_id: str
    telegram_poll_seconds: float

    @classmethod
    def from_env(cls):
        return cls(
            app_env=os.getenv("APP_ENV", "development"),
            symbol=os.getenv("SYMBOL", "EUR/USD"),
            db_path=os.getenv("DB_PATH", "data/liquiditysweep.db"),
            mt5_enabled=_bool("MT5_ENABLED"),
            mt5_demo_only=_bool("MT5_DEMO_ONLY", "true"),
            mt5_allowed_server=os.getenv("MT5_ALLOWED_SERVER", "").strip(),
            mt5_symbol=os.getenv("MT5_SYMBOL", "EURUSD").strip(),
            mt5_timeframe=os.getenv("MT5_TIMEFRAME", "M5").upper(),
            mt5_bars=max(20, int(os.getenv("MT5_BARS", "200"))),
            twelve_data_api_key=os.getenv("TWELVE_DATA_API_KEY", "").strip(),
            twelve_data_symbol=os.getenv("TWELVE_DATA_SYMBOL", "EUR/USD").strip(),
            telegram_enabled=_bool("TELEGRAM_ENABLED"),
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
            telegram_allowed_user_id=os.getenv("TELEGRAM_ALLOWED_USER_ID", "").strip(),
            telegram_poll_seconds=max(1.0, float(os.getenv("TELEGRAM_POLL_SECONDS", "2"))),
        )
