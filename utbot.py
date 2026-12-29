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