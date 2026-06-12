# Конфигурация бота
import os

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
ADMIN_IDS = [
    int(user_id.strip())
    for user_id in os.getenv("ADMIN_IDS", "1632468526").split(",")
    if user_id.strip()
]

PROXY_URL = os.getenv("PROXY_URL", "").strip() or None

# Цена подписки в Telegram Stars
PRICE_IN_STARS = 150   # 150 звезд ≈ 150 рублей

# Торговые параметры (можно менять)
SYMBOLS = [
    {"symbol": "BTC/USDT:USDT", "name": "BTC"},
    {"symbol": "ETH/USDT:USDT", "name": "ETH"},
    {"symbol": "SOL/USDT:USDT", "name": "SOL"},
    {"symbol": "BNB/USDT:USDT", "name": "BNB"},
    {"symbol": "KAS/USDT:USDT", "name": "KAS"},
    {"symbol": "TRX/USDT:USDT", "name": "TRX"},
    {"symbol": "XRP/USDT:USDT", "name": "XRP"},
    {"symbol": "TONCOIN/USDT:USDT", "name": "TON"},
    {"symbol": "DOGE/USDT:USDT", "name": "DOGE"},
    {"symbol": "HYPE/USDT:USDT", "name": "HYPE"},
    {"symbol": "ZEC/USDT:USDT", "name": "ZEC"},
    {"symbol": "MEME/USDT:USDT", "name": "MEME"},
]
SYMBOL = SYMBOLS[0]["symbol"]
TIMEFRAMES = ['15m', '1h', '4h']   # порядок важен: 15m – для входа, старшие – фильтры
ATR_PERIOD = 14
SL_MULTIPLIER = 1.5
TP1_MULTIPLIER = 3.0
TP2_MULTIPLIER = 4.5
MIN_SIGNAL_INTERVAL = 7200          # 2 часа между сигналами одного направления

DIVERGENCE_LOOKBACK = 50            # свечей для поиска дивергенций
FIB_LOOKBACK = 150                  # свечей для определения тренда под Фибо
FIB_LEVELS = [0.236, 0.382, 0.5, 0.618, 0.786]
FIB_EXTENSIONS = [1.272, 1.618]
