import asyncio
import logging
import time
import ccxt
import pandas as pd
import numpy as np
from scipy.signal import argrelextrema
from ta.trend import EMAIndicator, MACD
from ta.momentum import RSIIndicator
from ta.volatility import AverageTrueRange
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.types import Message, PreCheckoutQuery, LabeledPrice
from aiogram.client.session.aiohttp import AiohttpSession

from config import *
from subscriptions import SubscriptionManager

# ========== НАСТРОЙКА ЛОГИРОВАНИЯ ==========
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# ========== ПОДКЛЮЧЕНИЕ К MEXC ==========
exchange = ccxt.mexc({'options': {'defaultType': 'swap'}})

# ========== ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ДЛЯ АНАЛИЗА ==========
# ... (ВСТАВЬТЕ СЮДА ВСЕ ВАШИ ФУНКЦИИ ОТ fetch_ohlcv_safe ДО format_signal_message ВКЛЮЧИТЕЛЬНО) ...
# Они у вас есть в текущем main.py, просто скопируйте их сюда.

def fetch_ohlcv_safe(symbol, tf, limit=200):
    try:
        return exchange.fetch_ohlcv(symbol, timeframe=tf, limit=limit)
    except Exception as e:
        logging.error(f"Ошибка загрузки {symbol} {tf}: {e}")
        return None

def calculate_indicators(df):
    df['EMA_12'] = EMAIndicator(close=df['close'], window=12).ema_indicator()
    df['EMA_26'] = EMAIndicator(close=df['close'], window=26).ema_indicator()
    df['EMA_50'] = EMAIndicator(close=df['close'], window=50).ema_indicator()
    df['EMA_200'] = EMAIndicator(close=df['close'], window=200).ema_indicator()
    df['RSI_14'] = RSIIndicator(close=df['close'], window=14).rsi()
    macd = MACD(close=df['close'])
    df['MACD'] = macd.macd()
    df['MACD_signal'] = macd.macd_signal()
    df['ATR_14'] = AverageTrueRange(high=df['high'], low=df['low'], close=df['close'], window=ATR_PERIOD).average_true_range()
    df['volume_sma20'] = df['volume'].rolling(window=20).mean()
    df['support_50'] = df['low'].rolling(window=50).min()
    df['resistance_50'] = df['high'].rolling(window=50).max()
    return df

def find_peaks_troughs(series, order=5):
    series_clean = series.dropna()
    if len(series_clean) < 2*order:
        return np.array([]), np.array([])
    peaks = argrelextrema(series_clean.values, np.greater, order=order)[0]
    troughs = argrelextrema(series_clean.values, np.less, order=order)[0]
    return peaks, troughs

def detect_rsi_divergence(df, lookback=DIVERGENCE_LOOKBACK):
    price = df['close'].iloc[-lookback:].dropna()
    rsi = df['RSI_14'].iloc[-lookback:].dropna()
    if len(price) < 20 or len(rsi) < 20:
        return None
    price_peaks, price_troughs = find_peaks_troughs(price, order=3)
    rsi_peaks, rsi_troughs = find_peaks_troughs(rsi, order=3)
    if len(price_troughs) >= 2 and len(rsi_troughs) >= 2:
        p1 = price_troughs[-2]
        p2 = price_troughs[-1]
        r1 = rsi_troughs[-2] if len(rsi_troughs) >= 2 else None
        r2 = rsi_troughs[-1]
        if r1 is not None and price.iloc[p2] < price.iloc[p1] and rsi.iloc[r2] > rsi.iloc[r1]:
            return 'bullish'
    if len(price_peaks) >= 2 and len(rsi_peaks) >= 2:
        p1 = price_peaks[-2]
        p2 = price_peaks[-1]
        r1 = rsi_peaks[-2] if len(rsi_peaks) >= 2 else None
        r2 = rsi_peaks[-1]
        if r1 is not None and price.iloc[p2] > price.iloc[p1] and rsi.iloc[r2] < rsi.iloc[r1]:
            return 'bearish'
    return None

def detect_macd_divergence(df, lookback=DIVERGENCE_LOOKBACK):
    price = df['close'].iloc[-lookback:].dropna()
    macd = df['MACD'].iloc[-lookback:].dropna()
    if len(price) < 20 or len(macd) < 20:
        return None
    price_peaks, price_troughs = find_peaks_troughs(price, order=3)
    macd_peaks, macd_troughs = find_peaks_troughs(macd, order=3)
    if len(price_troughs) >= 2 and len(macd_troughs) >= 2:
        p1 = price_troughs[-2]
        p2 = price_troughs[-1]
        m1 = macd_troughs[-2] if len(macd_troughs) >= 2 else None
        m2 = macd_troughs[-1]
        if m1 is not None and price.iloc[p2] < price.iloc[p1] and macd.iloc[m2] > macd.iloc[m1]:
            return 'bullish'
    if len(price_peaks) >= 2 and len(macd_peaks) >= 2:
        p1 = price_peaks[-2]
        p2 = price_peaks[-1]
        m1 = macd_peaks[-2] if len(macd_peaks) >= 2 else None
        m2 = macd_peaks[-1]
        if m1 is not None and price.iloc[p2] > price.iloc[p1] and macd.iloc[m2] < macd.iloc[m1]:
            return 'bearish'
    return None

def get_fib_levels(df, lookback=FIB_LOOKBACK):
    df_seg = df.iloc[-lookback:]
    high = df_seg['high'].max()
    low = df_seg['low'].min()
    current = df['close'].iloc[-1]
    if current > (high + low) / 2:
        start, end, direction = low, high, 'up'
    else:
        start, end, direction = high, low, 'down'
    diff = end - start
    levels = {}
    for lvl in FIB_LEVELS:
        levels[lvl] = start + diff * lvl if direction == 'up' else start - diff * lvl
    extensions = {}
    for ext in FIB_EXTENSIONS:
        extensions[ext] = start + diff * ext if direction == 'up' else start - diff * ext
    return levels, extensions, direction

def near_fib_level(price, levels, threshold_pct=0.5):
    for lvl, val in levels.items():
        if abs(price - val) / price * 100 < threshold_pct:
            return lvl, val
    return None

def format_price(value):
    value = float(value)
    abs_value = abs(value)
    if abs_value >= 1000:
        return f"{value:.0f}"
    if abs_value >= 1:
        return f"{value:.4f}".rstrip('0').rstrip('.')
    if abs_value >= 0.01:
        return f"{value:.6f}".rstrip('0').rstrip('.')
    return f"{value:.10f}".rstrip('0').rstrip('.')

def get_ticker_price(ticker):
    for key in ('last', 'close'):
        value = ticker.get(key)
        if value is not None:
            return float(value)

    bid = ticker.get('bid')
    ask = ticker.get('ask')
    if bid is not None and ask is not None:
        return (float(bid) + float(ask)) / 2

    return None

def get_trend_condition(df):
    if len(df) < 200:
        return 'neutral'
    ema50 = df['EMA_50'].iloc[-1]
    ema200 = df['EMA_200'].iloc[-1]
    price = df['close'].iloc[-1]
    if price > ema200 and ema50 > ema200:
        return 'bullish'
    if price < ema200 and ema50 < ema200:
        return 'bearish'
    return 'neutral'

def get_ma_cross_signal(df):
    ema12 = df['EMA_12'].iloc[-1]
    ema26 = df['EMA_26'].iloc[-1]
    p12 = df['EMA_12'].iloc[-2]
    p26 = df['EMA_26'].iloc[-2]
    if p12 <= p26 and ema12 > ema26:
        return 'bullish'
    if p12 >= p26 and ema12 < ema26:
        return 'bearish'
    return None

def get_rsi_signal(df):
    rsi = df['RSI_14'].iloc[-1]
    prev = df['RSI_14'].iloc[-2]
    if np.isnan(rsi) or np.isnan(prev):
        return None
    if prev < 30 <= rsi:
        return 'bullish'
    if rsi < 30:
        return 'bullish'
    if prev > 70 >= rsi:
        return 'bearish'
    if rsi > 70:
        return 'bearish'
    return None

def get_macd_signal(df):
    macd = df['MACD'].iloc[-1]
    sig = df['MACD_signal'].iloc[-1]
    p_macd = df['MACD'].iloc[-2]
    p_sig = df['MACD_signal'].iloc[-2]
    if np.isnan(macd) or np.isnan(sig):
        return None
    if p_macd <= p_sig and macd > sig:
        return 'bullish'
    if p_macd >= p_sig and macd < sig:
        return 'bearish'
    return None

def get_volume_signal(df):
    last_vol = df['volume'].iloc[-1]
    avg_vol = df['volume_sma20'].iloc[-1]
    if avg_vol == 0:
        return None
    if last_vol > avg_vol * 2.0:
        price_change = (df['close'].iloc[-1] - df['close'].iloc[-2]) / df['close'].iloc[-2]
        if price_change > 0.003:
            return 'bullish'
        if price_change < -0.003:
            return 'bearish'
    return None

def get_sr_break_signal(df, current_price):
    res = df['resistance_50'].iloc[-1]
    sup = df['support_50'].iloc[-1]
    prev_close = df['close'].iloc[-2]
    if prev_close < res and current_price > res:
        return 'bullish'
    if prev_close > sup and current_price < sup:
        return 'bearish'
    return None

def detect_candle_pattern(df):
    if len(df) < 2:
        return None
    last = df.iloc[-1]
    prev = df.iloc[-2]
    body = abs(last['close'] - last['open'])
    low_wick = last['low'] - min(last['open'], last['close'])
    high_wick = max(last['open'], last['close']) - last['high']
    if low_wick > 2 * body and high_wick < body:
        return 'bullish'
    if high_wick > 2 * body and low_wick < body:
        return 'bearish'
    if prev['close'] < prev['open'] and last['close'] > last['open'] and last['close'] > prev['open'] and last['open'] < prev['close']:
        return 'bullish'
    if prev['close'] > prev['open'] and last['close'] < last['open'] and last['close'] < prev['open'] and last['open'] > prev['close']:
        return 'bearish'
    return None

def analyze_timeframes(symbol):
    data = {}
    for tf in TIMEFRAMES:
        ohlcv = fetch_ohlcv_safe(symbol, tf, limit=200)
        if ohlcv is None or len(ohlcv) < 100:
            return None
        df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df = calculate_indicators(df)
        df['rsi_div'] = detect_rsi_divergence(df)
        df['macd_div'] = detect_macd_divergence(df)
        data[tf] = df
    return data

def generate_trade_signal(data, current_price, symbol_name):
    df_15m = data.get('15m')
    if df_15m is None:
        return None
    atr = df_15m['ATR_14'].iloc[-1]
    if np.isnan(atr) or atr <= 0:
        return None

    div_1h = data['1h']['rsi_div'].iloc[-1] or data['1h']['macd_div'].iloc[-1]
    div_4h = data['4h']['rsi_div'].iloc[-1] or data['4h']['macd_div'].iloc[-1]
    has_div = div_1h is not None or div_4h is not None
    div_dir = None
    if div_1h == 'bullish' or div_4h == 'bullish':
        div_dir = 'bullish'
    elif div_1h == 'bearish' or div_4h == 'bearish':
        div_dir = 'bearish'

    trend_4h = get_trend_condition(data['4h'])
    trend_1h = get_trend_condition(data['1h'])
    long_allowed = trend_4h != 'bearish' and trend_1h != 'bearish'
    short_allowed = trend_4h != 'bullish' and trend_1h != 'bullish'

    bullish = []
    bearish = []

    sig = get_ma_cross_signal(data['15m'])
    if sig == 'bullish': bullish.append("Золотой крест 15m")
    elif sig == 'bearish': bearish.append("Мёртвый крест 15m")

    sig = get_rsi_signal(data['15m'])
    if sig == 'bullish': bullish.append("RSI перепродан/выход из 30")
    elif sig == 'bearish': bearish.append("RSI перекуплен/выход из 70")

    sig = get_macd_signal(data['15m'])
    if sig == 'bullish': bullish.append("MACD бычий крест")
    elif sig == 'bearish': bearish.append("MACD медвежий крест")

    sig = get_volume_signal(data['15m'])
    if sig == 'bullish': bullish.append("Объёмный всплеск вверх")
    elif sig == 'bearish': bearish.append("Объёмный всплеск вниз")

    sig = get_sr_break_signal(data['15m'], current_price)
    if sig == 'bullish': bullish.append("Пробой сопротивления")
    elif sig == 'bearish': bearish.append("Пробой поддержки")

    sig = detect_candle_pattern(data['15m'])
    if sig == 'bullish': bullish.append("Бычий свечной паттерн")
    elif sig == 'bearish': bearish.append("Медвежий свечной паттерн")

    if div_dir == 'bullish':
        bullish.append("Дивергенция на 1H/4H")
    elif div_dir == 'bearish':
        bearish.append("Дивергенция на 1H/4H")

    fib_levels, fib_ext, fib_dir = get_fib_levels(data['4h'])
    near = near_fib_level(current_price, fib_levels)
    if near:
        lvl, val = near
        if fib_dir == 'up' and lvl in [0.382, 0.5, 0.618]:
            bullish.append(f"Цена у Фибо {lvl} ({format_price(val)})")
        elif fib_dir == 'down' and lvl in [0.382, 0.5, 0.618]:
            bearish.append(f"Цена у Фибо {lvl} ({format_price(val)})")

    long_cond = (len(bullish) >= 2) or (len(bullish) >= 1 and has_div and div_dir == 'bullish')
    short_cond = (len(bearish) >= 2) or (len(bearish) >= 1 and has_div and div_dir == 'bearish')

    if long_cond and long_allowed:
        entry = current_price
        sl = entry - atr * SL_MULTIPLIER
        tp1 = entry + atr * TP1_MULTIPLIER
        tp2 = entry + atr * TP2_MULTIPLIER
        return {
            'symbol': symbol_name,
            'direction': 'LONG',
            'entry': entry,
            'sl': sl,
            'tp1': tp1,
            'tp2': tp2,
            'reasons': bullish[:3],
            'atr': atr,
            'fib_levels': fib_levels,
            'fib_extensions': fib_ext,
        }
    if short_cond and short_allowed:
        entry = current_price
        sl = entry + atr * SL_MULTIPLIER
        tp1 = entry - atr * TP1_MULTIPLIER
        tp2 = entry - atr * TP2_MULTIPLIER
        return {
            'symbol': symbol_name,
            'direction': 'SHORT',
            'entry': entry,
            'sl': sl,
            'tp1': tp1,
            'tp2': tp2,
            'reasons': bearish[:3],
            'atr': atr,
            'fib_levels': fib_levels,
            'fib_extensions': fib_ext,
        }
    return None

def format_signal_message(signal):
    if signal['direction'] == 'LONG':
        emoji = "🟢"
        sl_change = (signal['entry'] - signal['sl']) / signal['entry'] * 100
        tp1_change = (signal['tp1'] - signal['entry']) / signal['entry'] * 100
        tp2_change = (signal['tp2'] - signal['entry']) / signal['entry'] * 100
    else:
        emoji = "🔴"
        sl_change = (signal['sl'] - signal['entry']) / signal['entry'] * 100
        tp1_change = (signal['entry'] - signal['tp1']) / signal['entry'] * 100
        tp2_change = (signal['entry'] - signal['tp2']) / signal['entry'] * 100

    msg = f"{emoji} *{signal['direction']} {signal['symbol']}*\n"
    msg += f"💰 Вход: `${format_price(signal['entry'])}`\n"
    msg += f"🛑 Стоп-лосс: `${format_price(signal['sl'])}` ({sl_change:+.2f}%)\n"
    msg += f"🎯 Тейк-профит 1: `${format_price(signal['tp1'])}` ({tp1_change:+.2f}%)\n"
    msg += f"🎯 Тейк-профит 2: `${format_price(signal['tp2'])}` ({tp2_change:+.2f}%)\n"
    msg += f"📊 Причины: {', '.join(signal['reasons'])}\n"
    if 'fib_levels' in signal:
        msg += f"\n📐 *Уровни Фибоначчи (4h)*:\n"
        for lvl, val in signal['fib_levels'].items():
            msg += f"  {lvl}: {format_price(val)} "
        msg += f"\n🎯 *Расширения*: "
        for ext, val in signal['fib_extensions'].items():
            msg += f"{ext}: {format_price(val)} "
    msg += f"\n📈 ATR(14): `${format_price(signal['atr'])}`"
    return msg

# ========== ФОНОВАЯ РАССЫЛКА СИГНАЛОВ ==========
last_signals = {}

async def market_analyzer_loop(bot: Bot, sub_manager: SubscriptionManager):
    while True:
        try:
            ticker = exchange.fetch_ticker(SYMBOL)
            price = float(ticker['last'])
            data = analyze_timeframes()  # эта функция должна быть определена выше
            if data is None:
                await asyncio.sleep(60)
                continue
            signal = generate_trade_signal(data, price)  # и эта
            if signal:
                now = time.time()
                if (now - last_signal_time) > MIN_SIGNAL_INTERVAL or signal['direction'] != last_signal_dir:
                    active_users = sub_manager.get_all_active_users()
                    for uid in active_users:
                        try:
                            await bot.send_message(uid, format_signal_message(signal), parse_mode='Markdown')
                        except Exception as e:
                            logging.warning(f"Не удалось отправить сигнал {uid}: {e}")
                    last_signal_time = now
                    last_signal_dir = signal['direction']
                    logging.info(f"Сигнал {signal['direction']} разослан {len(active_users)} пользователям")
            await asyncio.sleep(60)
        except Exception as e:
            logging.error(f"Ошибка в анализаторе: {e}")
            await asyncio.sleep(60)

# ========== ОБРАБОТЧИКИ КОМАНД И ПЛАТЕЖЕЙ ==========
async def market_analyzer_loop(bot: Bot, sub_manager: SubscriptionManager):
    while True:
        for item in SYMBOLS:
            symbol = item["symbol"]
            symbol_name = item["name"]
            try:
                data = analyze_timeframes(symbol)
                if data is None:
                    continue
                ticker = exchange.fetch_ticker(symbol)
                price = get_ticker_price(ticker)
                if price is None:
                    price = float(data['15m']['close'].iloc[-1])
                signal = generate_trade_signal(data, price, symbol_name)
                if signal:
                    now = time.time()
                    last = last_signals.get(symbol_name, {"time": 0, "direction": None})
                    if (now - last["time"]) > MIN_SIGNAL_INTERVAL or signal['direction'] != last["direction"]:
                        active_users = sub_manager.get_all_active_users()
                        for uid in active_users:
                            try:
                                await bot.send_message(uid, format_signal_message(signal), parse_mode='Markdown')
                            except Exception as e:
                                logging.warning(f"Не удалось отправить сигнал {uid}: {e}")
                        last_signals[symbol_name] = {"time": now, "direction": signal['direction']}
                        logging.info(f"Сигнал {signal['direction']} {symbol_name} разослан {len(active_users)} пользователям")
            except Exception as e:
                logging.error(f"Ошибка в анализаторе {symbol_name}: {e}")
            await asyncio.sleep(1)
        await asyncio.sleep(60)

async def buy_command(message: Message, bot: Bot, sub_manager: SubscriptionManager):
    if sub_manager.is_active(message.from_user.id):
        await message.answer("✅ У вас уже есть активная подписка!")
        return
    prices = [LabeledPrice(label="Подписка на 30 дней", amount=PRICE_IN_STARS)]
    await bot.send_invoice(
        chat_id=message.chat.id,
        title="Доступ к торговым сигналам",
        description="Месяц получения сигналов LONG/SHORT со стопами и тейками",
        payload="subscription_30_days",
        currency="XTR",
        prices=prices,
    )

async def pre_checkout_query_handler(pre_checkout_query: PreCheckoutQuery, bot: Bot):
    logging.info(f"Pre-checkout от {pre_checkout_query.from_user.id}")
    await pre_checkout_query.answer(ok=True)

async def successful_payment_handler(message: Message, sub_manager: SubscriptionManager):
    logging.info(f"Успешный платёж от {message.from_user.id}")
    sub_manager.add_subscription(message.from_user.id, duration_days=30)
    await message.answer(
        "🎉 *Оплата прошла успешно!*\n"
        "Ваша подписка активна на 30 дней.\n"
        "Теперь вы будете получать все торговые сигналы.",
        parse_mode='Markdown'
    )
async def status_command(message: Message, sub_manager: SubscriptionManager):
    user_id = message.from_user.id
    # Проверяем, администратор ли это
    if user_id in ADMIN_IDS:
        await message.answer("👑 *Вы администратор.* У вас бессрочный бесплатный доступ.", parse_mode='Markdown')
        return
    
    expires_at = sub_manager.get_expiration_date(user_id)
    if expires_at is None:
        await message.answer("❌ *У вас нет активной подписки.*\nИспользуйте /buy для оформления.", parse_mode='Markdown')
    else:
        remaining_seconds = expires_at - int(time.time())
        if remaining_seconds > 0:
            days_left = remaining_seconds // 86400
            hours_left = (remaining_seconds % 86400) // 3600
            await message.answer(
                f"✅ *У вас активная подписка!*\n"
                f"Осталось дней: *{days_left}* (или {hours_left} часов).\n"
                f"Дата окончания: `{time.strftime('%Y-%m-%d', time.localtime(expires_at))}`",
                parse_mode='Markdown'
            )
        else:
            await message.answer("❌ *Ваша подписка истекла.*\nИспользуйте /buy для продления.", parse_mode='Markdown')
# ========== ЗАПУСК БОТА ==========
async def inst_command(message: Message):
    await message.answer(
        "Бот дает только сигналы, бот не торгует. Вы все делаете на свой страх и риск, "
        "создатель бота не несет ответственности если вы потеряете деньги, бот хорошо дает "
        "сигнал лонг или шорт, но стоп лосс или тейк профит это все примерно думайте сами "
        "может где то задрать повыше или наоборот тут нужно понимать что происходит на рынке. "
        "Если вы оплатили подписку и вам не приходят сигналы это не значит что бот не работает, "
        "это значит что бот ждет когда все условия совпадут, может пройти день, два, три как "
        "только бот видит благоприятную ситуацию для лонга или шорта он отправляет сигнал.\n\n"
        "The bot only gives signals, the bot does not trade. You do everything at your own risk, "
        "the creator of the bot is not responsible if you lose money, the bot gives a good long "
        "or short signal, but a stop loss or take profit is all about it, think for yourself, "
        "maybe you can raise it higher somewhere or vice versa. Here you need to understand what "
        "is happening in the market. If you have paid for a subscription and you do not receive "
        "signals, this does not mean that the bot is not working, it means that the bot is waiting "
        "for all the conditions to match, it may take a day, two, three as soon as the bot sees "
        "a favorable situation for long or short, it sends a signal."
    )

async def admin_command(message: Message, bot: Bot, sub_manager: SubscriptionManager):
    if message.from_user.id not in ADMIN_IDS:
        return

    active_subscribers = sub_manager.get_active_subscriber_count()
    total_subscribers = sub_manager.get_total_subscriber_count()

    try:
        star_balance = await bot.get_my_star_balance()
        stars = star_balance.amount
    except Exception as e:
        logging.error(f"Не удалось получить баланс Stars: {e}")
        stars = "ошибка получения"

    await message.answer(
        "🔐 Админка\n\n"
        f"👥 Активных подписчиков: {active_subscribers}\n"
        f"📋 Всего пользователей с подпиской в базе: {total_subscribers}\n"
        f"⭐️ Баланс Stars: {stars}"
    )

async def main():
    if not TELEGRAM_TOKEN:
        raise RuntimeError("TELEGRAM_TOKEN is not set")

    session = None
    if PROXY_URL:
        session = AiohttpSession(proxy=PROXY_URL)
    bot = Bot(token=TELEGRAM_TOKEN, session=session)
    await bot.delete_webhook(drop_pending_updates=False)
    dp = Dispatcher()
    sub_manager = SubscriptionManager()

    # Регистрация команд (ВСЕ должны быть здесь)
    @dp.message(Command("start"))
    async def start_cmd(message: Message):
        await message.answer(
            "🤖 Сигнальный бот для BTC, ETH, SOL, BNB, KAS, TRX, XRP, TON, DOGE, HYPE, ZEC, MEME\n\n"
            "✅ Сигналы LONG и SHORT с готовыми уровнями:\n"
            "🛑 Стоп-лосс (1.5 ATR)\n"
            "🎯 Два тейк-профита (3 и 4.5 ATR)\n\n"
            "📊 Умный анализ:\n"
            "🔹 Дивергенции RSI/MACD (ранние развороты)\n"
            "🔹 Уровни Фибоначчи (коррекция и расширения)\n"
            "🔹 Трендовый фильтр (EMA50/200)\n"
            "🔹 Объёмные всплески, пробои S/R, свечные паттерны\n\n"
            "💰 Подписка — Telegram Stars (30 дней) - 150 ⭐️\n"
            "Команды:\n"
            "/start – приветствие\n"
            "/buy – оформить подписку\n"
            "/status -- посмотреть статус подписки\n"
            "/inst - инструкция\n"
            "⭐️ Звезды покупайте через @PremiumBot в этом боте купить нельзя только подписка.\n\n"
            "🤖 Signal bot for BTC, ETH, SOL, BNB, KAS, TRX, XRP, TON, DOGE, HYPE, ZEC, MEME\n\n"
            "✅ LONG and SHORT signals with ready levels:\n"
            "🛑 Stop loss (1.5 ATR)\n"
            "🎯 Two take profits (3 and 4.5 ATR)\n\n"
            "📊 Smart Analysis:\n"
            "🔹 RSI/MACD divergences (early reversals)\n"
            "🔹 Fibonacci levels (correction and extensions)\n"
            "🔹 Trend Filter (EMA50/200)\n"
            "🔹 Volume spikes, S/R breakouts, candle patterns\n\n"
            "💰 Telegram Stars subscription (30 days) - 150 ⭐️\n"
            "Commands:\n"
            "/start – welcome\n"
            "/buy – subscribe\n"
            "/status -- view subscription status\n"
            "/inst - instructions\n"
            "⭐️ Buy stars through @PremiumBot in this bot you can not buy only a subscription."
        )

    @dp.message(Command("buy"))
    async def buy_cmd(message: Message):
        await buy_command(message, bot, sub_manager)

    @dp.message(Command("status"))
    async def status_cmd(message: Message):
        await status_command(message, sub_manager)

    @dp.message(Command("inst"))
    async def inst_cmd(message: Message):
        await inst_command(message)

    @dp.message(Command("admin"))
    async def admin_cmd(message: Message):
        await admin_command(message, bot, sub_manager)

    @dp.pre_checkout_query()
    async def pre_checkout(query: PreCheckoutQuery):
        await pre_checkout_query_handler(query, bot)

    @dp.message(F.successful_payment)
    async def paid(message: Message):
        await successful_payment_handler(message, sub_manager)

    # Запуск фоновой задачи и поллинга
    asyncio.create_task(market_analyzer_loop(bot, sub_manager))
    logging.info("Бот запущен")
    await dp.start_polling(bot)
if __name__ == "__main__":
    asyncio.run(main())
