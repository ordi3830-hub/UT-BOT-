import os


def _b(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def _i(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _f(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _s(name, default=""):
    return os.environ.get(name, default).strip()


class Cfg:
    # BingX
    BINGX_API_KEY = _s("BINGX_API_KEY")
    BINGX_API_SECRET = _s("BINGX_API_SECRET")

    # Telegram
    TG_TOKEN = _s("TELEGRAM_BOT_TOKEN")
    TG_CHAT_ID = _s("TELEGRAM_CHAT_ID")

    # Trading
    TRADE_ENABLED = _b("TRADE_ENABLED", False)
    MARGIN_COIN = _s("MARGIN_COIN", "USDT")
    LEVERAGE = _i("LEVERAGE", 5)
    ORDER_NOTIONAL_USDT = _f("ORDER_NOTIONAL_USDT", 100.0)

    # Escaneo
    SCAN_INTERVAL_SEC = _i("SCAN_INTERVAL_SEC", 60)
    INTERVAL = _s("CANDLE_INTERVAL", "5m")
    KLINE_LIMIT = _i("KLINE_LIMIT", 300)
    MAX_SYMBOLS = _i("MAX_SYMBOLS", 0)
    SYMBOL_FILTER = [x.strip().upper() for x in _s("SYMBOL_FILTER").split(",") if x.strip()]
    # Cuantas senales (las mejores por score) enviar por ciclo. 0 = todas.
    TOP_SIGNALS = _i("TOP_SIGNALS", 3)

    # UT Bot
    UT_MULT_BUY = _f("UT_MULT_BUY", 2.0)
    UT_ATR_BUY = _i("UT_ATR_BUY", 1)
    UT_MULT_SELL = _f("UT_MULT_SELL", 2.0)
    UT_ATR_SELL = _i("UT_ATR_SELL", 1)

    # Estado
    STATE_FILE = _s("STATE_FILE", "./data/state.json")


cfg = Cfg()