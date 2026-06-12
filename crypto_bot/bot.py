import time
import requests
import ccxt
import pandas as pd
import numpy as np
from ta.trend import EMAIndicator, MACD
from ta.momentum import RSIIndicator
from ta.volatility import AverageTrueRange
from scipy.signal import argrelextrema  # для поиска локальных экстремумов
# ================= НАСТРОЙКИ (ЗАПОЛНИ СВОИ) =================
TELEGRAM_TOKEN = "8068858439:AAEOhRgkVjpF53G_7LHBnGsZgvvWTpuV2YI"
CHAT_ID = "1632468526"
PROXY_URL = "http://W2NffqCq:qbjaq7xZ@103.149.85.243:64934"   # оставляем как есть

SYMBOL = "BTC/USDT:USDT"
TIMEFRAMES = ['15m', '1h', '4h']  # порядок важен: сначала мелкий для входа
ATR_PERIOD = 14
SL_MULTIPLIER = 1.5
TP1_MULTIPLIER = 3.0
TP2_MULTIPLIER = 4.5
MIN_SIGNAL_INTERVAL = 7200  # 2 часа
DIVERGENCE_LOOKBACK = 50    # свечей для поиска дивергенций
FIB_LOOKBACK = 150          # свечей для поиска тренда под Фибоначчи
FIB_LEVELS = [0.236, 0.382, 0.5, 0.618, 0.786]
FIB_EXTENSIONS = [1.272, 1.618]
# ==============================================

proxies = {"http": PROXY_URL, "https": PROXY_URL}
exchange = ccxt.mexc({'options': {'defaultType': 'swap'}})

last_signal_time = 0
last_signal_direction = None

def send_alert(message):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    try:
        r = requests.post(url, json={"chat_id": CHAT_ID, "text": message, "parse_mode": "Markdown"}, proxies=proxies, timeout=10)
        if r.status_code != 200:
            print(f"ТГ ошибка: {r.text}")
    except Exception as e:
        print(f"Ошибка отправки: {e}")

def fetch_ohlcv_safe(tf, limit=250):
    try:
        return exchange.fetch_ohlcv(SYMBOL, timeframe=tf, limit=limit)
    except Exception as e:
        print(f"Ошибка загрузки {tf}: {e}")
        return None

def calculate_indicators(df):
    # EMA
    df['EMA_12'] = EMAIndicator(close=df['close'], window=12).ema_indicator()
    df['EMA_26'] = EMAIndicator(close=df['close'], window=26).ema_indicator()
    df['EMA_50'] = EMAIndicator(close=df['close'], window=50).ema_indicator()
    df['EMA_200'] = EMAIndicator(close=df['close'], window=200).ema_indicator()
    # RSI
    df['RSI_14'] = RSIIndicator(close=df['close'], window=14).rsi()
    # MACD
    macd = MACD(close=df['close'])
    df['MACD'] = macd.macd()
    df['MACD_signal'] = macd.macd_signal()
    # ATR
    df['ATR_14'] = AverageTrueRange(high=df['high'], low=df['low'], close=df['close'], window=ATR_PERIOD).average_true_range()
    # Объем SMA20
    df['volume_sma20'] = df['volume'].rolling(window=20).mean()
    # S/R 50
    df['support_50'] = df['low'].rolling(window=50).min()
    df['resistance_50'] = df['high'].rolling(window=50).max()
    return df

def find_local_extremes(series, order=5, mode='minmax'):
    """Возвращает индексы локальных минимумов и максимумов"""
    if mode == 'min':
        return argrelextrema(series.values, np.less_equal, order=order)[0]
    elif mode == 'max':
        return argrelextrema(series.values, np.greater_equal, order=order)[0]
    else:
        mins = argrelextrema(series.values, np.less_equal, order=order)[0]
        maxs = argrelextrema(series.values, np.greater_equal, order=order)[0]
        return mins, maxs

def find_rsi_divergence(df, lookback=50):
    """Ищет бычью и медвежью дивергенции RSI"""
    if len(df) < lookback:
        return None
    price = df['close'].values
    rsi = df['RSI_14'].values
    # Находим локальные минимумы и максимумы цены и RSI
    price_mins, price_maxs = find_local_extremes(df['close'], order=5)
    rsi_mins, rsi_maxs = find_local_extremes(df['RSI_14'], order=5)
    
    # Бычья дивергенция: цена делает более низкий минимум, RSI делает более высокий минимум
    bull_div = False
    if len(price_mins) >= 2 and len(rsi_mins) >= 2:
        last_price_min_idx = price_mins[-1]
        prev_price_min_idx = price_mins[-2]
        last_rsi_min_idx = rsi_mins[-1] if rsi_mins[-1] <= last_price_min_idx else rsi_mins[-2]
        prev_rsi_min_idx = rsi_mins[-2] if len(rsi_mins)>=2 else None
        if prev_rsi_min_idx is not None:
            if price[last_price_min_idx] < price[prev_price_min_idx] and rsi[last_rsi_min_idx] > rsi[prev_rsi_min_idx]:
                bull_div = True
    # Медвежья дивергенция: цена делает более высокий максимум, RSI делает более низкий максимум
    bear_div = False
    if len(price_maxs) >= 2 and len(rsi_maxs) >= 2:
        last_price_max_idx = price_maxs[-1]
        prev_price_max_idx = price_maxs[-2]
        last_rsi_max_idx = rsi_maxs[-1] if rsi_maxs[-1] <= last_price_max_idx else rsi_maxs[-2]
        prev_rsi_max_idx = rsi_maxs[-2] if len(rsi_maxs)>=2 else None
        if prev_rsi_max_idx is not None:
            if price[last_price_max_idx] > price[prev_price_max_idx] and rsi[last_rsi_max_idx] < rsi[prev_rsi_max_idx]:
                bear_div = True
    if bull_div:
        return 'bullish'
    if bear_div:
        return 'bearish'
    return None

def find_macd_divergence(df, lookback=50):
    """Дивергенция MACD линии (не гистограммы)"""
    if len(df) < lookback:
        return None
    price = df['close'].values
    macd = df['MACD'].values
    price_mins, price_maxs = find_local_extremes(df['close'], order=5)
    macd_mins, macd_maxs = find_local_extremes(df['MACD'], order=5)
    
    bull_div = False
    if len(price_mins) >= 2 and len(macd_mins) >= 2:
        last_p_min = price_mins[-1]
        prev_p_min = price_mins[-2]
        last_m_min = macd_mins[-1] if macd_mins[-1] <= last_p_min else macd_mins[-2]
        prev_m_min = macd_mins[-2] if len(macd_mins)>=2 else None
        if prev_m_min is not None:
            if price[last_p_min] < price[prev_p_min] and macd[last_m_min] > macd[prev_m_min]:
                bull_div = True
    bear_div = False
    if len(price_maxs) >= 2 and len(macd_maxs) >= 2:
        last_p_max = price_maxs[-1]
        prev_p_max = price_maxs[-2]
        last_m_max = macd_maxs[-1] if macd_maxs[-1] <= last_p_max else macd_maxs[-2]
        prev_m_max = macd_maxs[-2] if len(macd_maxs)>=2 else None
        if prev_m_max is not None:
            if price[last_p_max] > price[prev_p_max] and macd[last_m_max] < macd[prev_m_max]:
                bear_div = True
    if bull_div:
        return 'bullish'
    if bear_div:
        return 'bearish'
    return None

def calculate_fibonacci_levels(df, current_price):
    """Определяет последний тренд (максимум-минимум) и возвращает уровни Фибоначчи"""
    if len(df) < FIB_LOOKBACK:
        return None
    # Находим глобальный максимум и минимум за FIB_LOOKBACK свечей
    price_high = df['high'].max()
    price_low = df['low'].min()
    # Определяем направление последнего тренда: если текущая цена ближе к максимуму -> тренд вверх
    trend_up = (current_price - price_low) > (price_high - current_price)
    if trend_up:
        start = price_low
        end = price_high
        levels = {}
        for lvl in FIB_LEVELS:
            levels[lvl] = start + (end - start) * lvl
        ext = {}
        for ext_lvl in FIB_EXTENSIONS:
            ext[ext_lvl] = end + (end - start) * (ext_lvl - 1)
        return {'trend': 'up', 'start': start, 'end': end, 'levels': levels, 'extensions': ext}
    else:
        start = price_high
        end = price_low
        levels = {}
        for lvl in FIB_LEVELS:
            levels[lvl] = start - (start - end) * lvl
        ext = {}
        for ext_lvl in FIB_EXTENSIONS:
            ext[ext_lvl] = end - (start - end) * (ext_lvl - 1)
        return {'trend': 'down', 'start': start, 'end': end, 'levels': levels, 'extensions': ext}

def get_trend_condition(df):
    if len(df) < 200:
        return 'neutral'
    ema50 = df['EMA_50'].iloc[-1]
    ema200 = df['EMA_200'].iloc[-1]
    price = df['close'].iloc[-1]
    if price > ema200 and ema50 > ema200:
        return 'bullish'
    elif price < ema200 and ema50 < ema200:
        return 'bearish'
    else:
        return 'neutral'

def get_ma_cross_signal(df):
    ema12 = df['EMA_12'].iloc[-1]
    ema26 = df['EMA_26'].iloc[-1]
    prev12 = df['EMA_12'].iloc[-2]
    prev26 = df['EMA_26'].iloc[-2]
    if prev12 <= prev26 and ema12 > ema26:
        return 'bullish'
    if prev12 >= prev26 and ema12 < ema26:
        return 'bearish'
    return None

def get_rsi_signal(df):
    rsi = df['RSI_14'].iloc[-1]
    prev_rsi = df['RSI_14'].iloc[-2]
    if np.isnan(rsi) or np.isnan(prev_rsi):
        return None
    if prev_rsi < 30 <= rsi or rsi < 30:
        return 'bullish'
    if prev_rsi > 70 >= rsi or rsi > 70:
        return 'bearish'
    return None

def get_macd_signal(df):
    macd = df['MACD'].iloc[-1]
    sig = df['MACD_signal'].iloc[-1]
    prev_macd = df['MACD'].iloc[-2]
    prev_sig = df['MACD_signal'].iloc[-2]
    if np.isnan(macd) or np.isnan(sig):
        return None
    if prev_macd <= prev_sig and macd > sig:
        return 'bullish'
    if prev_macd >= prev_sig and macd < sig:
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
        elif price_change < -0.003:
            return 'bearish'
    return None

def get_sr_break_signal(df, current_price):
    resistance = df['resistance_50'].iloc[-1]
    support = df['support_50'].iloc[-1]
    prev_close = df['close'].iloc[-2]
    if prev_close < resistance and current_price > resistance:
        return 'bullish'
    if prev_close > support and current_price < support:
        return 'bearish'
    return None

def detect_candle_pattern(df):
    if len(df) < 2:
        return None
    last = df.iloc[-1]
    prev = df.iloc[-2]
    body = abs(last['close'] - last['open'])
    lower_wick = last['low'] - min(last['open'], last['close'])
    upper_wick = max(last['open'], last['close']) - last['high']
    if lower_wick > 2 * body and upper_wick < body:
        return 'bullish'
    if upper_wick > 2 * body and lower_wick < body:
        return 'bearish'
    if prev['close'] < prev['open'] and last['close'] > last['open'] and \
       last['close'] > prev['open'] and last['open'] < prev['close']:
        return 'bullish'
    if prev['close'] > prev['open'] and last['close'] < last['open'] and \
       last['close'] < prev['open'] and last['open'] > prev['close']:
        return 'bearish'
    return None

def analyze_timeframes():
    data = {}
    for tf in TIMEFRAMES:
        ohlcv = fetch_ohlcv_safe(tf, limit=250)
        if ohlcv is None or len(ohlcv) < 100:
            return None
        df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df = calculate_indicators(df)
        data[tf] = df
    return data

def generate_trade_signal(data, current_price):
    """Расширенная логика с учетом дивергенций и Фибоначчи"""
    df_15m = data['15m']
    df_1h = data['1h']
    df_4h = data['4h']
    if df_15m is None:
        return None
    atr = df_15m['ATR_14'].iloc[-1]
    if np.isnan(atr) or atr <= 0:
        return None
    
    # Дивергенции на 1h и 4h
    rsi_div_1h = find_rsi_divergence(df_1h, DIVERGENCE_LOOKBACK)
    rsi_div_4h = find_rsi_divergence(df_4h, DIVERGENCE_LOOKBACK)
    macd_div_1h = find_macd_divergence(df_1h, DIVERGENCE_LOOKBACK)
    macd_div_4h = find_macd_divergence(df_4h, DIVERGENCE_LOOKBACK)
    
    # Объединяем дивергенции (сильный вес)
    bullish_div = any([rsi_div_1h=='bullish', rsi_div_4h=='bullish', macd_div_1h=='bullish', macd_div_4h=='bullish'])
    bearish_div = any([rsi_div_1h=='bearish', rsi_div_4h=='bearish', macd_div_1h=='bearish', macd_div_4h=='bearish'])
    
    # Уровни Фибоначчи на 4h
    fib = calculate_fibonacci_levels(df_4h, current_price)
    fib_near = None
    if fib:
        # Проверяем, находится ли цена близко к уровню Фибо (0.382,0.5,0.618)
        for lvl in FIB_LEVELS:
            level_price = fib['levels'][lvl]
            if abs(current_price - level_price) / current_price < 0.005:  # 0.5% допуск
                fib_near = f"уровень {lvl} Фибоначчи ({level_price:.0f})"
                break
    
    # Трендовые условия
    trend_4h = get_trend_condition(df_4h)
    trend_1h = get_trend_condition(df_1h)
    long_allowed = (trend_4h != 'bearish') and (trend_1h != 'bearish')
    short_allowed = (trend_4h != 'bullish') and (trend_1h != 'bullish')
    
    # Сигналы с 15m
    bullish_signals = []
    bearish_signals = []
    
    if get_ma_cross_signal(df_15m) == 'bullish':
        bullish_signals.append("Золотой крест 15m")
    elif get_ma_cross_signal(df_15m) == 'bearish':
        bearish_signals.append("Мёртвый крест 15m")
    
    rsi_15m = get_rsi_signal(df_15m)
    if rsi_15m == 'bullish':
        bullish_signals.append("RSI перепродан/выход из 30")
    elif rsi_15m == 'bearish':
        bearish_signals.append("RSI перекуплен/выход из 70")
    
    macd_15m = get_macd_signal(df_15m)
    if macd_15m == 'bullish':
        bullish_signals.append("MACD бычий крест")
    elif macd_15m == 'bearish':
        bearish_signals.append("MACD медвежий крест")
    
    vol_15m = get_volume_signal(df_15m)
    if vol_15m == 'bullish':
        bullish_signals.append("Объёмный всплеск вверх")
    elif vol_15m == 'bearish':
        bearish_signals.append("Объёмный всплеск вниз")
    
    sr_15m = get_sr_break_signal(df_15m, current_price)
    if sr_15m == 'bullish':
        bullish_signals.append("Пробой сопротивления")
    elif sr_15m == 'bearish':
        bearish_signals.append("Пробой поддержки")
    
    candle = detect_candle_pattern(df_15m)
    if candle == 'bullish':
        bullish_signals.append("Бычий свечной паттерн")
    elif candle == 'bearish':
        bearish_signals.append("Медвежий свечной паттерн")
    
    # Добавляем дивергенции как сильные сигналы
    if bullish_div:
        bullish_signals.append("Дивергенция RSI/MACD (бычья)")
    if bearish_div:
        bearish_signals.append("Дивергенция RSI/MACD (медвежья)")
    
    # Если есть дивергенция, можно уменьшить требуемое количество подтверждений
    required_signals = 2 if not (bullish_div or bearish_div) else 1
    
    # Принимаем решение
    if len(bullish_signals) >= required_signals and long_allowed:
        direction = 'LONG'
        reasons = bullish_signals[:3]
        entry = current_price
        sl = entry - atr * SL_MULTIPLIER
        tp1 = entry + atr * TP1_MULTIPLIER
        tp2 = entry + atr * TP2_MULTIPLIER
        if fib_near:
            reasons.append(f"Цена у {fib_near}")
        if (entry - sl) / entry < 0.002:
            return None
        return {
            'direction': direction,
            'entry': entry,
            'sl': sl,
            'tp1': tp1,
            'tp2': tp2,
            'reasons': reasons,
            'atr': atr,
            'fib': fib,
            'fib_near': fib_near,
            'divergence': bullish_div
        }
    
    if len(bearish_signals) >= required_signals and short_allowed:
        direction = 'SHORT'
        reasons = bearish_signals[:3]
        entry = current_price
        sl = entry + atr * SL_MULTIPLIER
        tp1 = entry - atr * TP1_MULTIPLIER
        tp2 = entry - atr * TP2_MULTIPLIER
        if fib_near:
            reasons.append(f"Цена у {fib_near}")
        if (sl - entry) / entry < 0.002:
            return None
        return {
            'direction': direction,
            'entry': entry,
            'sl': sl,
            'tp1': tp1,
            'tp2': tp2,
            'reasons': reasons,
            'atr': atr,
            'fib': fib,
            'fib_near': fib_near,
            'divergence': bearish_div
        }
    
    return None

def format_signal_message(signal, current_price):
    if signal['direction'] == 'LONG':
        emoji = "🟢"
        action = "LONG (покупка)"
        sl_change = (signal['entry'] - signal['sl']) / signal['entry'] * 100
        tp1_change = (signal['tp1'] - signal['entry']) / signal['entry'] * 100
        tp2_change = (signal['tp2'] - signal['entry']) / signal['entry'] * 100
    else:
        emoji = "🔴"
        action = "SHORT (продажа)"
        sl_change = (signal['sl'] - signal['entry']) / signal['entry'] * 100
        tp1_change = (signal['entry'] - signal['tp1']) / signal['entry'] * 100
        tp2_change = (signal['entry'] - signal['tp2']) / signal['entry'] * 100
    
    msg = f"{emoji} *{action} BTC*\n"
    msg += f"💰 Вход: `${signal['entry']:.0f}`\n"
    msg += f"🛑 Стоп-лосс: `${signal['sl']:.0f}` (`{sl_change:+.2f}%`)\n"
    msg += f"🎯 Тейк-профит 1: `${signal['tp1']:.0f}` (`{tp1_change:+.2f}%`)\n"
    msg += f"🎯 Тейк-профит 2: `${signal['tp2']:.0f}` (`{tp2_change:+.2f}%`)\n"
    msg += f"📊 *Причины:* {', '.join(signal['reasons'])}\n"
    if signal.get('fib_near'):
        msg += f"📐 Уровни Фибоначчи (4h): {', '.join([f'{k}: {v:.0f}' for k,v in signal['fib']['levels'].items()])}\n"
        msg += f"🎯 Расширения: {', '.join([f'{k}: {v:.0f}' for k,v in signal['fib']['extensions'].items()])}\n"
    msg += f"📈 ATR(14): `${signal['atr']:.0f}`"
    return msg

# ----------------------------------------------------------------
print("🚀 Бот с дивергенциями и Фибоначчи запущен")
send_alert("🧠 *Супер-бот с дивергенциями RSI/MACD и уровнями Фибоначчи запущен!*")

while True:
    try:
        ticker = exchange.fetch_ticker(SYMBOL)
        current_price = float(ticker['last'])
        
        data = analyze_timeframes()
        if data is None:
            time.sleep(60)
            continue
        
        signal = generate_trade_signal(data, current_price)
        if signal:
            now = time.time()
            if (now - last_signal_time) > MIN_SIGNAL_INTERVAL or signal['direction'] != last_signal_direction:
                msg = format_signal_message(signal, current_price)
                send_alert(msg)
                last_signal_time = now
                last_signal_direction = signal['direction']
                print(f"Отправлен сигнал {signal['direction']} на {current_price}")
        
        time.sleep(60)
    except Exception as e:
        print(f"Ошибка: {e}. Повтор через 60 сек")
        time.sleep(60)