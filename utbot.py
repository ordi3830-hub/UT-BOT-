"""
UT Bot portado a Python (misma logica que el Pine Script original).

Logica:
  - ATR(periodo) con suavizado Wilder (RMA), igual que ta.atr de TradingView.
  - Trailing stop: src -/+ mult*ATR que solo se mueve a favor (identico al
    calculo de UT Bot para compra y venta; ambos lados usan el mismo trailing).
  - Senal de compra: cruce alcista de close sobre el trailing Y close > trailing.
  - Senal de venta: cruce bajista de close bajo el trailing Y close < trailing.
"""
from dataclasses import dataclass
from typing import List, Optional, Tuple


@dataclass
class Candle:
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float


def _true_range(candles: List[Candle], i: int) -> float:
    c0 = candles[i - 1].close
    c = candles[i]
    return max(c.high - c.low, abs(c.high - c0), abs(c.low - c0))


def atr_series(candles: List[Candle], period: int) -> List[Optional[float]]:
    """ATR con RMA (Wilder), alineado al indice de cada vela. None si no hay datos."""
    n = len(candles)
    atrs: List[Optional[float]] = [None] * n
    if period <= 0 or n <= period + 1:
        return atrs

    idxs = []
    trs = []
    for i in range(1, n):
        idxs.append(i)
        trs.append(_true_range(candles, i))

    if len(trs) < period:
        return atrs

    first = sum(trs[:period]) / period
    atrs[idxs[period - 1]] = first
    prev = first
    for j in range(period, len(trs)):
        prev = (prev * (period - 1) + trs[j]) / period
        atrs[idxs[j]] = prev
    return atrs


def scan_signals(
    candles: List[Candle], mult: float, atr_period: int
) -> Tuple[bool, bool, Optional[float]]:
    """
    Procesa las velas (asumidas CONFIRMADAS) y devuelve:
        (buy_signal, sell_signal, trailing_actual)
    evaluados SOLO sobre la ultima vela. El trailing se recalcula desde cero
    con el historico entregado (~300 velas), igual que hace TradingView.
    """
    if mult <= 0 or atr_period <= 0 or len(candles) < atr_period + 3:
        return False, False, None

    atrs = atr_series(candles, atr_period)
    n = len(candles)

    prev_trail: Optional[float] = None  # trailing de la barra anterior
    prev_src: Optional[float] = None    # close de la barra anterior-1
    trail: Optional[float] = None
    cross_buy = False
    cross_sell = False

    for i in range(1, n):
        a = atrs[i]
        if a is None:
            continue
        src = candles[i].close
        nloss = mult * a

        if prev_trail is None:
            trail = src - nloss
        else:
            # cruce (equivalente a ta.crossover / ta.crossunder)
            cross_buy = src > trail and prev_src is not None and prev_src <= prev_trail
            cross_sell = trail > src and prev_src is not None and prev_src >= prev_trail

            if src > prev_trail and (prev_src is not None and prev_src > prev_trail):
                trail = max(prev_trail, src - nloss)
            elif src < prev_trail and (prev_src is not None and prev_src < prev_trail):
                trail = min(prev_trail, src + nloss)
            else:
                trail = (src - nloss) if src > prev_trail else (src + nloss)

        prev_trail = trail
        prev_src = src

    if trail is None:
        return False, False, None

    last_close = candles[-1].close
    buy = bool(cross_buy and last_close > trail)
    sell = bool(cross_sell and last_close < trail)
    return buy, sell, trail


# =========================
# Ranking de senales (score 0-100)
# =========================
def ema_last(candles: List[Candle], period: int) -> Optional[float]:
    """EMA con semilla SMA (parity de ta.ema). None si no hay suficientes velas."""
    if period <= 0 or len(candles) < period:
        return None
    k = 2.0 / (period + 1.0)
    e = sum(c.close for c in candles[:period]) / period
    for c in candles[period:]:
        e = c.close * k + e * (1.0 - k)
    return e


def rsi_last(candles: List[Candle], period: int = 14) -> Optional[float]:
    """RSI de Wilder sobre los cierres. None si no hay suficientes velas."""
    if len(candles) < period + 1:
        return None
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        d = candles[i].close - candles[i - 1].close
        if d >= 0:
            gains += d
        else:
            losses -= d
    avg_gain = gains / period
    avg_loss = losses / period
    for i in range(period + 1, len(candles)):
        d = candles[i].close - candles[i - 1].close
        g = d if d > 0 else 0.0
        l = -d if d < 0 else 0.0
        avg_gain = (avg_gain * (period - 1) + g) / period
        avg_loss = (avg_loss * (period - 1) + l) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def signal_score(
    candles: List[Candle],
    side: str,
    trail: Optional[float],
    atr_period: int,
    vol_ma_len: int = 20,
) -> float:
    """
    Puntua la calidad de una senal UT Bot (0-100). Componentes:

      1. Fuerza del breakout (40 pts): distancia del close al trailing medida
         en unidades de ATR. Mas lejos = ruptura mas Convencida.
      2. Volumen (25 pts): volumen de la vela senal vs su media de 20 periodos.
      3. Tendencia (20 pts): acuerdo con EMA50/EMA200 (precio y cruce de EMAs).
      4. Momentum RSI (15 pts): RSI en la direccion de la senal, con penalizacion
         en extremos (sobrecompra/sobreventa pueden anticipar agotamiento).

    Cuanto mas alto, mejor senal.
    """
    if not candles or trail is None:
        return 0.0
    last = candles[-1]
    atrs = atr_series(candles, atr_period)
    atr = atrs[-1]
    if atr is None or atr <= 0:
        return 0.0

    score = 0.0

    # 1) Fuerza del breakout: |close - trail| / ATR  (40 pts, tope 3 ATR)
    dist_atr = abs(last.close - trail) / atr
    score += 40.0 * min(dist_atr / 3.0, 1.0)

    # 2) Volumen senal vs media 20 (25 pts). ratio>=2 => tope.
    vols = [c.volume for c in candles[-vol_ma_len:] if c.volume > 0]
    if len(vols) >= 5:
        avg_vol = sum(vols[:-1]) / (len(vols) - 1) if len(vols) > 1 else vols[-1]
        if avg_vol > 0:
            ratio = last.volume / avg_vol
            score += 25.0 * min(ratio / 2.0, 1.0)

    # 3) Tendencia EMA50/EMA200 (20 pts)
    e50 = ema_last(candles, 50)
    e200 = ema_last(candles, 200)
    if e50 is not None and e200 is not None:
        if side == "LONG":
            if last.close > e50 > e200:
                score += 20.0
            elif last.close > e200:
                score += 10.0
        else:
            if last.close < e50 < e200:
                score += 20.0
            elif last.close < e200:
                score += 10.0
    elif e50 is not None:
        # Sin EMA200 (historial corto): acuerdo simple precio vs EMA50
        if (side == "LONG" and last.close > e50) or (side == "SHORT" and last.close < e50):
            score += 10.0

    # 4) Momentum RSI (15 pts): a favor de la direccion, castigo en extremos
    rsi = rsi_last(candles, 14)
    if rsi is not None:
        if side == "LONG":
            if 55.0 <= rsi <= 75.0:
                score += 15.0
            elif 50.0 <= rsi < 55.0 or 75.0 < rsi <= 80.0:
                score += 7.0
            # RSI<50 o >80 (extremo): 0 pts
        else:
            if 25.0 <= rsi <= 45.0:
                score += 15.0
            elif 45.0 < rsi <= 50.0 or 20.0 <= rsi < 25.0:
                score += 7.0

    return round(min(score, 100.0), 1)